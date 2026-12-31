# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class L10n_BeBceCode(models.Model):
    _name = 'l10n_be.bce.code'
    _description = "BCE Code"
    _order = 'type, code, id'
    _rec_names_search = ['code', 'name']

    type = fields.Selection(
        selection=[
            ('legal_form', "Legal Form"),
            ('legal_status', "Legal Status"),
            ('legal_situation', "Legal Situation"),
            ('function', "Function"),
            ('nace', "NACEBEL Activity"),
        ],
        required=True,
    )
    code = fields.Char(required=True)
    name = fields.Char(required=True, translate=True)
    nace_version = fields.Char(string="NACEBEL Version", help="Version of the NACEBEL nomenclature: 2003, 2008 or 2025.")

    # the same NACEBEL code can have another meaning in another version
    _unique_code = models.UniqueIndex(
        "(type, code, COALESCE(nace_version, ''))",
        "This BCE code already exists.",
    )

    @api.depends('type', 'code', 'name')
    @api.depends_context('l10n_be_bce_short_name')
    def _compute_display_name(self):
        for bce_code in self:
            if bce_code.type != 'nace':
                bce_code.display_name = bce_code.name
                continue
            code = bce_code._format_nace_code()
            if self.env.context.get('l10n_be_bce_short_name'):
                bce_code.display_name = code
            else:
                bce_code.display_name = f"{code} - {bce_code.name}"

    def _format_nace_code(self):
        """Return the code as BCE displays it: 69.201 for 69201, 72.200.01 for 7220001."""
        self.ensure_one()
        code = self.code or ''
        return '.'.join(filter(None, [code[:2], code[2:5], code[5:]]))

    @api.model
    def _get_or_create_from_bce(self, codes):
        """BCE has no list of its codes: they are created the first time they are received.

        :param codes: list of (type, code as returned by the parser)
        :return: dict {(type, code, nace_version): record}
        """
        breakpoint()
        values = {(type_, code['code'], code.get('nace_version')): code['names'] for type_, code in codes}
        BceCode = self.sudo()  # any user updating a contact can receive a new code
        records = {
            (record.type, record.code, record.nace_version or None): record
            for record in BceCode.search([
                ('type', 'in', [type_ for type_, _code, _version in values]),
                ('code', 'in', [code for _type, code, _version in values]),
            ])
        }
        missing = [key for key in values if key not in records]
        new_records = BceCode.with_context(lang=None).create([
            {
                'type': type_,
                'code': code,
                'nace_version': version,
                'name': next(iter(values[type_, code, version].values()), code),
            }
            for type_, code, version in missing
        ])
        languages = [lang for lang, _name in self.env['res.lang'].get_installed()]
        for key, record in zip(missing, new_records):
            translations = {lang: values[key][lang[:2]] for lang in languages if values[key].get(lang[:2])}
            if translations:
                record.update_field_translations('name', translations)
            records[key] = record
        return {key: records[key].with_env(self.env) for key in values}
