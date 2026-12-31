# Part of Odoo. See LICENSE file for full copyright and licensing details.
from copy import deepcopy
from datetime import date
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, freeze_time, new_test_user, tagged

from odoo.addons.l10n_be_bce_sync.tests.common import BceCommon
from odoo.addons.l10n_be_bce_sync.tools.bce_client import BceAccountError, BceClient, BceError, BceUnavailableError


def code(value, name, **kwargs):
    return {'code': value, 'names': {'fr': f"{name} (fr)", 'nl': f"{name} (nl)"}, **kwargs}


def holder(function, name=None, number=None, start_date=date(2020, 1, 1), end_date=None, representative=None):
    return {
        'function': function, 'name': name, 'enterprise_number': number,
        'start_date': start_date, 'end_date': end_date, 'representative': representative,
    }


# codes that do not exist in BCE, not to conflict with synchronized ones
DIRECTOR = code('T10002', "Director")
MANAGER = code('T10003', "Manager")
ENTERPRISE = {
    'number': '0477472701',
    'legal_form': code('T610', "Limited company"),
    'status': code('TAC', "Active"),
    'situation': code('T000', "Normal"),
    'start_date': date(2002, 5, 17),
    'nace': [code('T9201', "Accounting", nace_version='2025'), code('T9201', "Old accounting", nace_version='2008')],
    'holders': [holder(DIRECTOR, "Jane Doe"), holder(MANAGER, number='0428759497', representative="John Doe")],
}


@tagged('post_install', '-at_install')
class TestBceFetch(BceCommon):
    _test_user_groups = ('base.group_system', 'base.group_partner_manager')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.belgium = cls.env.ref('base.be')
        cls.client = cls._create_company("ABC Construction", 'BE0477472701')

    @classmethod
    def _create_company(cls, name, vat):
        return cls.env['res.partner'].create({
            'name': name, 'is_company': True, 'country_id': cls.belgium.id, 'vat': vat,
        })

    def setUp(self):
        super().setUp()
        self.enterprises = {'0477472701': deepcopy(ENTERPRISE)}  # data, None or exception
        self.establishments = []
        self.requests = []

        def get_enterprise(client, number):
            self.requests.append(('enterprise', number))
            result = self.enterprises[number]
            if isinstance(result, Exception):
                raise result
            return result

        def get_establishments(client, number):
            self.requests.append(('establishments', number))
            if isinstance(self.establishments, Exception):
                raise self.establishments
            return self.establishments

        self.startPatcher(patch.object(BceClient, 'get_enterprise', get_enterprise))
        self.startPatcher(patch.object(BceClient, 'get_establishments', get_establishments))

    def _get_holder(self, name):
        return self.client.l10n_be_bce_holder_ids.filtered(lambda h: h.name == name)

    def test_fetch(self):
        self.client.l10n_be_bce_vat_regime = 'mixed'
        action = self.client.action_l10n_be_bce_fetch()
        self.assertEqual(action['params']['type'], 'success')
        self.assertTrue(self.client.l10n_be_bce_synced)
        self.assertTrue(self.client.l10n_be_bce_last_sync)
        self.assertEqual(self.client.l10n_be_bce_legal_form_id.code, 'T610')
        self.assertEqual(self.client.equity_legal_form, "Limited company (fr)")
        self.assertEqual(self.client.l10n_be_bce_legal_status_id.code, 'TAC')
        self.assertEqual(self.client.l10n_be_bce_legal_situation_id.code, 'T000')
        self.assertEqual(self.client.equity_formation_date, date(2002, 5, 17))
        self.assertEqual(self.client.l10n_be_bce_vat_regime, 'mixed', "BCE does not know the VAT regime")
        self.assertEqual(set(self.client.l10n_be_bce_nace_ids.mapped('nace_version')), {'2008', '2025'})
        self.assertEqual(self._get_holder("Jane Doe").function_id.code, 'T10002')
        self.assertEqual(self._get_holder('0428759497').representative_name, "John Doe")
        self.assertEqual(self.requests, [('enterprise', '0477472701')], "There is no address to look for")

    def test_code_translations(self):
        self.env['res.lang'].sudo()._activate_lang('nl_BE')
        self.client.action_l10n_be_bce_fetch()
        status = self.client.l10n_be_bce_legal_status_id
        self.assertEqual(status.with_context(lang='nl_BE').name, "Active (nl)")
        self.assertEqual(status.with_context(lang='en_US').name, "Active (fr)")

    def test_fetch_again_keeps_linked_contacts(self):
        self.client.action_l10n_be_bce_fetch()
        jane, john = self.env['res.partner'].create([{'name': "Jane Doe"}, {'name': "John Doe"}])
        holders = self.client.l10n_be_bce_holder_ids
        codes = self.client.l10n_be_bce_nace_ids
        self._get_holder("Jane Doe").holder_id = jane
        self._get_holder('0428759497').representative_id = john
        self.client.action_l10n_be_bce_fetch()
        self.assertEqual(self.client.l10n_be_bce_holder_ids, holders)
        self.assertEqual(self.client.l10n_be_bce_nace_ids, codes)
        self.assertEqual(self._get_holder("Jane Doe").holder_id, jane)
        self.assertEqual(self._get_holder('0428759497').representative_id, john)
        self.enterprises['0477472701']['holders'][1]['representative'] = "Mary Doe"
        self.client.action_l10n_be_bce_fetch()
        self.assertEqual(self._get_holder('0428759497').representative_name, "Mary Doe")
        self.assertFalse(self._get_holder('0428759497').representative_id, "John is not the representative anymore")

    def test_former_holder(self):
        self.client.action_l10n_be_bce_fetch()
        former_holders = self.enterprises['0477472701']['holders']
        self.enterprises['0477472701']['holders'] = former_holders[1:]
        for day in ('2026-03-02', '2026-03-05'):
            with freeze_time(day):
                self.client.action_l10n_be_bce_fetch()
            self.assertEqual(self._get_holder("Jane Doe").end_date, date(2026, 3, 2))
        self.enterprises['0477472701']['holders'] = former_holders
        self.client.action_l10n_be_bce_fetch()
        self.assertFalse(self._get_holder("Jane Doe").end_date)
        self.assertEqual(len(self.client.l10n_be_bce_holder_ids), 2)

    def test_company_holder_linked_by_number(self):
        self.client.action_l10n_be_bce_fetch()
        self.assertFalse(self._get_holder('0428759497').holder_id)
        contact = self._create_company("Holding", 'BE0428759497')
        self.env['res.partner'].create({'name': "Employee of Holding", 'parent_id': contact.id})
        self.client.action_l10n_be_bce_fetch()
        self.assertEqual(self._get_holder('0428759497').holder_id, contact)

    def test_only_companies_with_a_number(self):
        person = self.env['res.partner'].create({'name': "Jane Doe", 'parent_id': self.client.id})
        company = self.env['res.partner'].create({'name': "No number"})
        with self.assertRaises(UserError):
            (person + company).action_l10n_be_bce_fetch()
        self.assertFalse(self.requests)
        (person + company + self.client).action_l10n_be_bce_fetch()
        self.assertTrue(self.client.l10n_be_bce_synced)
        self.assertFalse(person.l10n_be_bce_synced or company.l10n_be_bce_synced)

    def test_organization_without_vat(self):
        """A non-profit organization can have a BCE number without being subject to VAT."""
        organization = self.env['res.partner'].create({
            'name': "Non-profit", 'country_id': self.belgium.id, 'additional_identifiers': {'BE_EN': '0428759497'},
        })
        self.enterprises['0428759497'] = deepcopy(ENTERPRISE)
        organization.action_l10n_be_bce_fetch()
        self.assertTrue(organization.l10n_be_bce_synced)

    def test_error_keeps_data(self):
        self.client.action_l10n_be_bce_fetch()
        last_sync = self.client.l10n_be_bce_last_sync
        self.env['res.partner'].create({
            'type': 'delivery', 'parent_id': self.client.id, 'street': "Rue Haute 3", 'zip': '1000',
        })
        changed = {**ENTERPRISE, 'status': code('TST', "Stopped"), 'holders': []}
        for enterprise, establishments in (
            (None, []),
            (BceError("Refused"), []),
            (BceUnavailableError("Unavailable"), []),
            (changed, BceUnavailableError("Unavailable")),
        ):
            with self.subTest(enterprise=enterprise), freeze_time('2030-01-01'):
                self.enterprises['0477472701'] = enterprise
                self.establishments = establishments
                # called without assertRaises, which would undo the changes
                try:
                    self.client._l10n_be_bce_sync(BceClient(self.company))
                except BceError:
                    pass
                else:
                    self.fail("The error should not be hidden")
                self.assertEqual(self.client.l10n_be_bce_last_sync, last_sync)
                self.assertEqual(self.client.l10n_be_bce_legal_status_id.code, 'TAC')
                self.assertFalse(self.client.l10n_be_bce_holder_ids.filtered('end_date'))

    def test_fetch_several_companies(self):
        refused = self._create_company("Refused", 'BE0428759497')
        last = self._create_company("Last", 'BE0403170701')
        self.enterprises['0428759497'] = BceError("No such number")
        self.enterprises['0403170701'] = deepcopy(ENTERPRISE)
        action = (refused + self.client + last).action_l10n_be_bce_fetch()
        self.assertEqual(action['params']['type'], 'warning')
        self.assertIn("Refused: No such number", action['params']['message'])
        self.assertEqual((refused + self.client + last).mapped('l10n_be_bce_synced'), [False, True, True])
        # the next requests are useless if the account is blocked
        self.requests.clear()
        self.enterprises['0428759497'] = BceAccountError("No requests left")
        (self.client + refused + last).action_l10n_be_bce_fetch()
        self.assertEqual([number for _operation, number in self.requests], ['0477472701', '0428759497'])

    def test_access_rights(self):
        groups = {'bce_user': 'base.group_user', 'bce_manager': 'base.group_user,base.group_partner_manager'}
        user, manager = (
            new_test_user(self.env, login=login, groups=group, company_id=self.company.id, company_ids=self.company.ids)
            for login, group in groups.items()
        )
        with self.assertRaises(AccessError):
            self.client.with_user(user).action_l10n_be_bce_fetch()
        self.assertFalse(self.requests)
        self.client.with_user(manager).action_l10n_be_bce_fetch()
        self.assertEqual(len(self.client.l10n_be_bce_holder_ids), 2)

    def test_establishment_numbers(self):
        def address(street, zip_code='1000', **kwargs):
            return {
                'type': 'other', 'parent_id': self.client.id, 'country_id': self.belgium.id,
                'street': street, 'zip': zip_code, **kwargs,
            }
        french, dutch, other_box, other_zip, twin_1, twin_2, employee, numbered = self.env['res.partner'].create([
            address("rue du Progres, 50", '1210'),
            address("Hoogstraat 3", street2="bus 12"),
            address("Rue Haute 31", street2="bte 2"),
            address("Rue du Progrès 50", '1000'),
            address("Rue Neuve 1"),
            address("Rue Neuve 1", type='delivery'),
            {'name': "Employee", 'parent_id': self.client.id},
            address("Rue Royale 10", l10n_be_bce_establishment_number='2000000009'),
        ])
        self.establishments = [
            {'number': '2147241191', 'zip': '1210', 'streets': ["Rue du Progrès 50", "Vooruitgangsstraat 50"]},
            {'number': '2147241290', 'zip': '1000', 'streets': ["Rue Haute 3 12", "Hoogstraat 3 12"]},
            {'number': '2000000001', 'zip': '1000', 'streets': ["Rue Neuve 1"]},
            {'number': '2000000002', 'zip': '1000', 'streets': ["Rue Royale 9"]},
            {'number': '2000000003', 'zip': '1000', 'streets': ["Rue Royale 10"]},
        ]
        self.client.write({'street': "Rue Royale 9", 'zip': '1000'})  # also the address of the employee
        contact_count = len(self.client.child_ids)
        self.client.action_l10n_be_bce_fetch()
        self.assertEqual(french.l10n_be_bce_establishment_number, '2147241191')
        self.assertEqual(dutch.l10n_be_bce_establishment_number, '2147241290')
        self.assertEqual(numbered.l10n_be_bce_establishment_number, '2000000009')
        for skipped in (other_box, other_zip, twin_1, twin_2, employee):
            self.assertFalse(skipped.l10n_be_bce_establishment_number, skipped.street)
        self.assertEqual(len(self.client.child_ids), contact_count, "No contact should be created")

    def test_normalize_street(self):
        normalize = self.env['res.partner']._l10n_be_bce_normalize_street
        for bce_street, street in (
            ("Route de Louvain-la-Neuve(BL) 4 8", "Route de Louvain-la-Neuve 4 bte 8"),
            ("Gaston Crommenlaan 6 0901", "Gaston Crommenlaan 6, box 901"),
            ("Voorstraat 37-45", "Voorstraat 37 - 45"),
            ("Rue Ducale 61 C", "rue ducale 61C"),
        ):
            self.assertEqual(normalize(bce_street), normalize(street))
        self.assertNotEqual(normalize("Rue Ducale 61 C"), normalize("Rue Ducale 61 B"))

    def test_fields_visible_before_first_fetch(self):
        with Form(self.env['res.partner']) as form:
            form.name = "New company"
            self.assertFalse(form.l10n_be_is_bce_company)
            form.country_id = self.belgium
            form.vat = 'BE0428759497'
            self.assertTrue(form.l10n_be_is_bce_company)
            form.l10n_be_bce_vat_regime = 'ordinary'
        french_company = self.env['res.partner'].create({
            'name': "French company", 'country_id': self.env.ref('base.fr').id, 'vat': 'FR23334175221',
        })
        employee = self.env['res.partner'].create({'name': "Employee", 'parent_id': self.client.id})
        self.assertFalse(french_company.l10n_be_is_bce_company or employee.l10n_be_is_bce_company)

    def test_same_niss(self):
        jane = self.env['res.partner'].create({'name': "Jane Doe", 'ubo_national_identifier': '85.07.30-033.28'})
        self.assertFalse(jane.l10n_be_bce_same_niss_partner_id)
        with Form(self.env['res.partner']) as form:
            form.name = "J. Doe"
            form.ubo_national_identifier = '85073003328'
            self.assertEqual(form.l10n_be_bce_same_niss_partner_id, jane)
            form.ubo_national_identifier = '85073003329'
            self.assertFalse(form.l10n_be_bce_same_niss_partner_id)

    def test_action_menu(self):
        action = self.env.ref('l10n_be_bce_sync.action_l10n_be_bce_fetch')
        result = action.with_context(active_model='res.partner', active_ids=self.client.ids).run()
        self.assertEqual(result['tag'], 'display_notification')
        self.assertTrue(self.client.l10n_be_bce_synced)
