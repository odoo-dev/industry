# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models, _

from ..tools.bce_client import BceClient


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    l10n_be_bce_username = fields.Char(related='company_id.l10n_be_bce_username', readonly=False)
    l10n_be_bce_password = fields.Char(related='company_id.l10n_be_bce_password', readonly=False)
    l10n_be_bce_mode = fields.Selection(related='company_id.l10n_be_bce_mode', readonly=False, required=True)

    def action_l10n_be_bce_test_connection(self):
        self.ensure_one()
        BceClient(self.company_id).test_connection()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'message': _("Connection Test Successful"),
                'type': 'success',
            },
        }
