# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from unittest.mock import patch

import requests
from lxml import etree

from odoo.exceptions import AccessError
from odoo.http.dispatcher import serialize_exception
from odoo.tests import freeze_time, new_test_user, tagged
from odoo.tools import file_open, mute_logger
from odoo.tools.zeep import Transport

from odoo.addons.l10n_be_bce_sync.tests.common import BceCommon
from odoo.addons.l10n_be_bce_sync.tools.bce_client import (
    ENDPOINTS,
    BceAccountError,
    BceClient,
    BceError,
    BceUnavailableError,
)

ENVELOPE = """<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
    <soap:Header>
        <ReplyContext xmlns="http://economie.fgov.be/kbopub/webservices/v1/messages">
            <RequestId>request</RequestId>
            <ReplyId>reply</ReplyId>
            <ReplyStatus><Code>{code}</Code><Description>BCE message</Description></ReplyStatus>
            <AccountBalance>2999</AccountBalance>
        </ReplyContext>
    </soap:Header>
    <soap:Body>{body}</soap:Body>
</soap:Envelope>"""
FAULT = """<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
    <soap:Body>
        <soap:Fault><faultcode>soap:Client</faultcode><faultstring>{message}</faultstring></soap:Fault>
    </soap:Body>
</soap:Envelope>"""
EMPTY_REPLY = '<{operation}Reply xmlns="http://economie.fgov.be/kbopub/webservices/v1/messages"/>'


@tagged('post_install', '-at_install')
class TestBceClient(BceCommon):
    _test_user_groups = ('base.group_system',)

    def setUp(self):
        super().setUp()
        self.requests = []
        self.reply = None  # content of the next replies, or exception
        self.reply_http_status = 200

        def post(transport, address, message, headers):
            self.requests.append((address, message))
            if isinstance(self.reply, Exception):
                raise self.reply
            response = requests.Response()
            response.status_code = self.reply_http_status
            response.headers['Content-Type'] = 'text/xml;charset=UTF-8'
            response._content = self.reply.encode()
            return response

        self.startPatcher(patch.object(Transport, 'post', post))

    def _set_reply(self, operation, code='00001', filename=None):
        if filename:
            with file_open(f'l10n_be_bce_sync/tests/files/{filename}') as file:
                body = file.read()
        else:
            body = EMPTY_REPLY.format(operation=operation)
        self.reply = ENVELOPE.format(code=code, body=body)

    def test_get_enterprise(self):
        self._set_reply('ReadEnterprise', filename='enterprise.xml')
        enterprise = BceClient(self.company).get_enterprise('0314595348')
        self.assertEqual(enterprise['number'], '0314595348')
        self.assertEqual(enterprise['status'], {'code': 'AC', 'names': {'fr': "Actif", 'nl': "Actief"}})
        self.assertEqual(enterprise['situation']['code'], '000')
        self.assertEqual(enterprise['start_date'], date(1968, 1, 1), "The timezone of the date should be ignored")
        self.assertEqual(enterprise['legal_form'], {
            'code': '610',
            'names': {'fr': "Société à responsabilité limitée", 'nl': "Besloten vennootschap"},
        }, "A SPRL should be read as a SRL")

    def test_nace_newest_version_of_each_group(self):
        self._set_reply('ReadEnterprise', filename='enterprise.xml')
        nace = BceClient(self.company).get_enterprise('0314595348')['nace']
        self.assertEqual(
            [(activity['nace_version'], activity['code']) for activity in nace],
            [('2025', '84130'), ('2008', '62010'), ('2008', '84112')],
        )

    def test_holders(self):
        self._set_reply('ReadEnterprise', filename='enterprise.xml')
        holders = BceClient(self.company).get_enterprise('0314595348')['holders']
        self.assertEqual(
            [(h['function']['code'], h['name'], h['enterprise_number'], h['start_date'], h['end_date']) for h in holders],
            [
                ('10008', "Mary Doe", '0788006323', date(2014, 9, 8), date(2025, 8, 1)),
                ('10002', "Jane Doe", None, date(2008, 2, 7), None),
                ('10031', None, '0840781746', date(2011, 12, 31), None),
                ('10003', "John Doe", '0447757344', date(2012, 5, 31), None),
            ],
        )

    def test_permanent_representative(self):
        """The representative is set on the company they represent, instead of being another holder."""
        self._set_reply('ReadEnterprise', filename='enterprise.xml')
        self.reply = self.reply.replace('447757344', '840781746')
        holders = BceClient(self.company).get_enterprise('0314595348')['holders']
        self.assertEqual({(h['function']['code'], h['name'], h['representative']) for h in holders}, {
            ('10002', "Jane Doe", None),
            ('10031', None, "John Doe"),
            ('10008', "Mary Doe", None),
        })

    def test_error_displayed_by_web_client(self):
        """The web client would display the traceback of an unknown exception."""
        for error_class in (BceError, BceAccountError, BceUnavailableError):
            error = serialize_exception(error_class("Message"))
            self.assertEqual(error['context'], {'exception_class': 'odoo.exceptions.UserError'})

    def test_natural_person(self):
        self._set_reply('ReadEnterprise', filename='enterprise.xml')
        self.reply = self.reply.replace('>ELP<', '>EPP<')
        self.assertEqual(BceClient(self.company).get_enterprise('0314595348')['legal_form']['code'], 'EPP')

    def test_get_establishments(self):
        self._set_reply('ReadEstablishmentByEnterpriseNumber', filename='establishments.xml')
        client = BceClient(self.company)
        self.assertEqual(client.get_establishments('0314595348'), [
            {'number': '2147241191', 'zip': '1210', 'streets': ["Rue du Progrès 50", "Vooruitgangsstraat 50"]},
            {'number': '2147241290', 'zip': '1000', 'streets': ["Rue Haute 3 12", "Hoogstraat 3 12"]},
        ])
        self._set_reply('ReadEstablishmentByEnterpriseNumber', code='00003')
        self.assertEqual(client.get_establishments('0314595348'), [])

    def test_request(self):
        """The password is never sent, and each request has its own timestamp."""
        self._set_reply('ReadEnterprise', code='00014')  # the dates of a full reply cannot be read with a frozen time
        client = BceClient(self.company)
        with freeze_time('2026-01-15 05:00:00') as frozen_time:
            client.get_enterprise('0314595348')
            frozen_time.tick(3600)
            client.get_enterprise('0314595348')
        timestamps = []
        for address, message in self.requests:
            self.assertEqual(address, ENDPOINTS['test'])
            self.assertNotIn(b'bce_secret', message)
            timestamps.append(etree.fromstring(message).xpath('//*[local-name()="Timestamp"]/*/text()'))
        self.assertEqual(timestamps, [
            ['2026-01-15T05:00:00Z', '2026-01-15T05:05:00Z'],
            ['2026-01-15T06:00:00Z', '2026-01-15T06:05:00Z'],
        ])

    def test_production_mode(self):
        self.company.l10n_be_bce_mode = 'production'
        self._set_reply('ReadEnterprise', filename='enterprise.xml')
        BceClient(self.company).get_enterprise('0314595348')
        self.assertEqual(self.requests[0][0], ENDPOINTS['production'])
        self.assertEqual(self.loaded_urls[0], ENDPOINTS['production'] + '?wsdl')

    def test_status_codes(self):
        client = BceClient(self.company)
        self._set_reply('ReadEnterprise', code='00014')
        self.assertIsNone(client.get_enterprise('0314595348'))
        for code in ('00005', '00010', '00016', '99999'):
            with self.subTest(code=code):
                self._set_reply('ReadEnterprise', code=code)
                with self.assertRaises(BceError) as error:
                    client.get_enterprise('0314595348')
                self.assertNotIsInstance(error.exception, (BceAccountError, BceUnavailableError))

    @mute_logger('odoo.addons.l10n_be_bce_sync.tools.bce_client')
    def test_faults(self):
        client = BceClient(self.company)
        self.reply_http_status = 500
        for message, error_class in (
            ("The security token could not be authenticated or authorized", BceAccountError),
            ("You must go to https://example.com and accept the terms of service!", BceAccountError),
            ("Quota Exceeded!", BceAccountError),
            ("Your balance is empty!", BceAccountError),
            ("Unmarshalling Error: invalid number", BceError),
        ):
            with self.subTest(message=message):
                self.reply = FAULT.format(message=message)
                with self.assertRaises(BceError) as error:
                    client.get_enterprise('0314595348')
                self.assertIs(type(error.exception), error_class)

    @mute_logger('odoo.addons.l10n_be_bce_sync.tools.bce_client')
    def test_bce_unavailable(self):
        client = BceClient(self.company)
        for reply, http_status in (
            (requests.exceptions.ConnectTimeout(), 200),
            ("<html>Maintenance</html>", 503),
            ("not xml", 200),
        ):
            with self.subTest(reply=reply):
                self.reply = reply
                self.reply_http_status = http_status
                with self.assertRaises(BceUnavailableError):
                    client.get_enterprise('0314595348')

    @mute_logger('odoo.addons.l10n_be_bce_sync.tools.bce_client')
    def test_wsdl_unavailable(self):
        self.load_error = requests.exceptions.ConnectTimeout()
        with self.assertRaises(BceUnavailableError):
            BceClient(self.company)
        self.load_error = None
        for content in (b"not xml", b"<html>Maintenance</html>", b""):
            with self.subTest(content=content):
                self.wsdl_content = content
                with self.assertRaises(BceUnavailableError):
                    BceClient(self.company)

    def test_missing_credentials(self):
        self.company.l10n_be_bce_password = False
        with self.assertRaises(BceAccountError):
            BceClient(self.company)

    def test_credentials_access(self):
        user = new_test_user(
            self.env, login='bce_user', groups='base.group_user',
            company_id=self.company.id, company_ids=self.company.ids,
        )
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self.company.with_user(user).l10n_be_bce_password  # noqa: B018

    def test_settings(self):
        settings = self.env['res.config.settings'].create({
            'l10n_be_bce_username': 'new_user',
            'l10n_be_bce_password': 'new_secret',
            'l10n_be_bce_mode': 'production',
        })
        self.assertEqual(self.company.l10n_be_bce_username, 'new_user')
        self._set_reply('ReadCodeList', code='10001')
        action = settings.action_l10n_be_bce_test_connection()
        self.assertEqual(action['params']['type'], 'success')
        self.assertEqual(action['params']['message'], "Connection Test Successful")
        self.assertIn(b'META_CODE_LIST', self.requests[0][1])
