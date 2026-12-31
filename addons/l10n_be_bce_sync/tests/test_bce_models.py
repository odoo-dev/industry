# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.base.tests.common import BaseCommon


@tagged('post_install', '-at_install')
class TestBceModels(BaseCommon):
    _test_user_groups = ('base.group_system', 'base.group_partner_manager')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.BceCode = cls.env['l10n_be.bce.code']
        # codes that do not exist in BCE, not to conflict with synchronized ones
        cls.nace_2008, cls.president = cls.BceCode.create([
            {'type': 'nace', 'code': 'T8413', 'name': "Test activity", 'nace_version': '2008'},
            {'type': 'function', 'code': 'T1001', 'name': "President"},
        ])
        cls.client = cls.env['res.partner'].create({
            'name': "ABC Construction",
            'is_company': True,
            'l10n_be_bce_synced': True,
            'l10n_be_bce_nace_ids': cls.nace_2008.ids,
        })
        cls.holder = cls.env['l10n_be.bce.holder'].create({
            'partner_id': cls.client.id,
            'name': "Jane Doe",
            'function_id': cls.president.id,
            'start_date': '2021-02-15',
        })

    def test_code_unique_per_type_and_version(self):
        self.BceCode.create([
            {'type': 'nace', 'code': 'T8413', 'name': "Test activity", 'nace_version': '2025'},
            {'type': 'legal_form', 'code': 'T1001', 'name': "Test form"},
        ])
        for vals in (
            {'type': 'nace', 'code': 'T8413', 'name': "Duplicate", 'nace_version': '2008'},
            {'type': 'function', 'code': 'T1001', 'name': "Duplicate"},
        ):
            with (
                self.subTest(type=vals['type']),
                mute_logger('odoo.sql_db'),
                self.assertRaises(UniqueViolation),
                self.env.cr.savepoint(),
            ):
                self.BceCode.create(vals)

    def test_code_display_name(self):
        self.assertEqual(self.nace_2008.display_name, "T8.413 - Test activity")
        self.assertEqual(self.nace_2008.with_context(l10n_be_bce_short_name=True).display_name, "T8.413")
        for code, expected in (('69201', "69.201"), ('7220001', "72.200.01")):
            self.nace_2008.code = code
            self.assertEqual(self.nace_2008.with_context(l10n_be_bce_short_name=True).display_name, expected)
        self.assertEqual(self.president.display_name, "President")

    def test_same_person_with_two_functions(self):
        director = self.BceCode.create({'type': 'function', 'code': 'T1002', 'name': "Director"})
        self.holder.copy({'function_id': director.id})
        self.assertEqual(self.client.l10n_be_bce_holder_ids.function_id, self.president | director)

    def test_duplicated_contact_is_not_synchronized(self):
        duplicate = self.client.copy()
        self.assertFalse(duplicate.l10n_be_bce_synced)
        self.assertFalse(duplicate.l10n_be_bce_nace_ids)
        self.assertFalse(duplicate.l10n_be_bce_holder_ids)

    def test_access_rights(self):
        user = new_test_user(self.env, login='bce_user', groups='base.group_user')
        manager = new_test_user(self.env, login='bce_manager', groups='base.group_user,base.group_partner_manager')
        self.env.invalidate_all()
        self.assertEqual(self.holder.with_user(user).name, "Jane Doe")
        with self.assertRaises(AccessError):
            self.holder.with_user(user).name = "John Doe"
        self.holder.with_user(manager).holder_id = manager.partner_id
        self.assertEqual(self.holder.holder_id, manager.partner_id)
        with self.assertRaises(AccessError):
            self.president.with_user(manager).name = "Chair"

    def test_holder_of_another_company(self):
        other_company = self.env['res.company'].create({'name': "Other firm"})
        user = new_test_user(self.env, login='bce_user', groups='base.group_user')
        self.client.company_id = other_company
        self.env.invalidate_all()
        self.assertFalse(self.env['l10n_be.bce.holder'].with_user(user).search([('id', '=', self.holder.id)]))
