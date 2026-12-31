# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    l10n_be_bce_username = fields.Char(string="BCE Username", groups='base.group_system', copy=False)
    l10n_be_bce_password = fields.Char(string="BCE Password", groups='base.group_system', copy=False)
    l10n_be_bce_mode = fields.Selection(
        selection=[('test', "Test"), ('production', "Production")],
        string="BCE Mode",
        groups='base.group_system',
        required=True,
        default='test',
    )
