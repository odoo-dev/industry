# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from requests.exceptions import RequestException

from odoo.exceptions import UserError
from odoo.tools.zeep import Client, Plugin
from odoo.tools.zeep.exceptions import Error as ZeepError
from odoo.tools.zeep.exceptions import Fault
from odoo.tools.zeep.wsse import UsernameToken, utils

from .bce_parser import parse_enterprise, parse_establishment

_logger = logging.getLogger(__name__)

ENDPOINTS = {
    'test': 'https://kbopub-acc.economie.fgov.be/kbopubws180000/services/wsKBOPub',
    'production': 'https://kbopub.economie.fgov.be/kbopubws180000/services/wsKBOPub',
}
TERMS_URL = 'https://kbopub.economie.fgov.be/kbo-open-data/login'

# status codes of the replies, the ones starting with 1 are not deducted from the daily requests
SUCCESS_CODES = ('00001', '10001')
NO_DATA_CODES = ('00003', '10003')
CANCELLED_CODE = '00014'


class BceError(UserError):
    """BCE refused the request: the other companies can still be synchronized."""
    # the web client only knows the standard exceptions, the others are displayed with their traceback
    context = {'exception_class': 'odoo.exceptions.UserError'}


class BceAccountError(BceError):
    """The BCE account cannot be used (login, terms of service, daily limit): all the requests would fail."""


class BceUnavailableError(BceError):
    """BCE does not answer, or not properly: to be tried again later."""


class BceUsernameToken(UsernameToken):
    """Token with a new timestamp for each request, as they are only valid for 5 minutes."""
    # Each request gets its own fresh five-minute validity period.

    def apply(self, envelope, headers):
        now = datetime.now(timezone.utc)
        self.timestamp_token = utils.WSU.Timestamp(
            utils.WSU.Created(now.strftime('%Y-%m-%dT%H:%M:%SZ')),
            utils.WSU.Expires((now + timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M:%SZ')),
        )
        return super().apply(envelope, headers)


class DateTimezonePlugin(Plugin):
    """Remove the timezone of the dates (1968-01-01+01:00): zeep would replace these dates by None."""

    def ingress(self, envelope, http_headers, operation):
        for element in envelope.iter():
            if element.text and (match := re.fullmatch(r'\s*(\d{4}-\d{2}-\d{2})(?:Z|[+-]\d{2}:\d{2})\s*', element.text)):
                element.text = match[1]
        return envelope, http_headers


class BceClient:
    """Client of the CBE Public Search web service, using the BCE account of a company."""

    def __init__(self, company):
        company = company.sudo()  # the credentials are only readable by the administrators
        self.env = company.env  # stores the odoo environment inside the Python class, to access Odoo models self.env['res.partner']:
        #Note that this environment comes from the sudo() record, so operations using it also run in superuser mode.
        if not company.l10n_be_bce_username or not company.l10n_be_bce_password:
            raise BceAccountError(self.env._("Enter the BCE username and password of %s in the settings.", company.name))
        try:
            client = Client(
                f'{ENDPOINTS[company.l10n_be_bce_mode]}?wsdl',
                wsse=BceUsernameToken(company.l10n_be_bce_username, company.l10n_be_bce_password, use_digest=True),
                plugins=[DateTimezonePlugin()],
            )
            # WSDL - Connect to the correct BCE environment
            # wsse - Authenticate every outgoing request
            # plugins - Process incoming BCE responses
            self.service = client.service
        except (RequestException, ZeepError, ValueError) as error:  # ValueError: the document is not the expected WSDL
            _logger.warning("BCE: the WSDL cannot be loaded: %s", error)
            raise self._get_unavailable_error() from error

    def test_connection(self):
        """Raise an error if BCE refuses the login. This request is not deducted from the daily requests."""
        context, _body = self._request('ReadCodeList', CodeListId='META_CODE_LIST')
        # According to the method's docstring, this operation does not deduct from the request allowance,\
        # which is why it was selected for connection testing.
        self._check_status(context, SUCCESS_CODES + NO_DATA_CODES)

    def get_enterprise(self, number: str) -> dict | None:
        """Return the data of a company (see `parse_enterprise`), None if its number was cancelled."""
        context, body = self._request('ReadEnterprise', EnterpriseNumber=number)
        self._check_status(context, (*SUCCESS_CODES, CANCELLED_CODE))
        if context.ReplyStatus.Code == CANCELLED_CODE:
            return None
        if not body.Enterprise:
            raise BceUnavailableError(self.env._("BCE sent an empty answer. Try again later."))
        breakpoint()
        return parse_enterprise(body.Enterprise)

    def get_establishments(self, number: str) -> list[dict]:
        """Return the active establishment units of a company (see `parse_establishment`)."""
        context, body = self._request(
            'ReadEstablishmentByEnterpriseNumber', EnterpriseNumber=number, TypeOfResult='short',
        )
        self._check_status(context, SUCCESS_CODES + NO_DATA_CODES)
        return [parse_establishment(establishment) for establishment in body.Establishment]

    def _request(self, operation, **params):
        """Return the context (status, requests left) and the body of the reply."""
        request_context = {'Id': str(uuid4()), 'Language': ['fr', 'nl']}
        try:
            reply = self.service[operation](**params, _soapheaders={'requestContext': request_context})
        except Fault as fault:
            _logger.info("BCE: %s failed: %s", operation, fault.message)
            raise self._get_fault_error(fault) from fault
        except (RequestException, ZeepError) as error:
            _logger.warning("BCE: %s failed: %s", operation, error)
            raise self._get_unavailable_error() from error
        return reply.header.replyContext, reply.body

    def _get_unavailable_error(self):
        return BceUnavailableError(self.env._("BCE is not available at the moment. Try again later."))

    def _get_fault_error(self, fault):
        if not fault.code:  # the reply is not a SOAP fault, e.g. the HTML page of a maintenance
            return self._get_unavailable_error()
        message = fault.message or ''
        lower_message = message.lower()
        if 'terms of service' in lower_message:
            return BceAccountError(self.env._("Accept the BCE terms of service on %s, then try again.", TERMS_URL))
        if 'quota exceeded' in lower_message or 'balance is empty' in lower_message:
            return BceAccountError(self.env._("There are no BCE requests left for today. Try again tomorrow."))
        if 'security' in lower_message:
            return BceAccountError(self.env._("BCE refused the login. Check the username, the password and the mode in the settings."))
        return BceError(self.env._("BCE refused the request: %s", message))

    def _check_status(self, context, accepted_codes):
        status = context.ReplyStatus
        if status.Code in accepted_codes:
            return
        if status.Code == '00005':
            raise BceError(self.env._("This BCE number is not valid."))
        if status.Code == '00010':
            raise BceError(self.env._("This BCE number does not exist."))
        if status.Code == '00016':
            raise BceError(self.env._("This company is not active yet in BCE."))
        raise BceError(self.env._(
            "BCE refused the request: %(message)s (code %(code)s)", message=status.Description, code=status.Code,
        ))
