# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class L10n_BeBceHolder(models.Model):
    _name = 'l10n_be.bce.holder'
    _description = "BCE Holder"
    _order = 'start_date desc, id desc'

    partner_id = fields.Many2one(
        'res.partner',
        string="Company",
        required=True,
        index=True,
        ondelete='cascade',
        domain=[('parent_id', '=', False)],
    )
    company_id = fields.Many2one('res.company', related='partner_id.company_id', string="Visible to")
    name = fields.Char(
        string="Name in BCE",
        required=True,
        help="Name of the person, or BCE number of the company holding the function.",
    )
    # BCE gives no unique identifier for persons: their contact is chosen by the user
    holder_id = fields.Many2one(
        'res.partner',
        string="Holder",
        index='btree_not_null',
        domain="['|', ('company_id', '=', False), ('company_id', 'parent_of', company_id)] if company_id else []",
    )
    enterprise_number = fields.Char(
        help="BCE number of the company holding the function, or represented by the person.",
    )
    representative_name = fields.Char(string="Representative in BCE")
    representative_id = fields.Many2one(
        'res.partner',
        string="Permanent Representative",
        index='btree_not_null',
        domain="['|', ('company_id', '=', False), ('company_id', 'parent_of', company_id)] if company_id else []",
        help="Person representing the company that holds the function.",
    )
    function_id = fields.Many2one(
        'l10n_be.bce.code',
        string="Function",
        required=True,
        ondelete='restrict',
        domain=[('type', '=', 'function')],
    )
    start_date = fields.Date()
    end_date = fields.Date()
