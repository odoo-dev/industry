# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tools import SQL
from odoo.tools.misc import remove_accents

from ..tools.bce_client import BceAccountError, BceClient, BceError, BceUnavailableError

BOX_WORDS = {'boite', 'box', 'bte', 'bus'}


class ResPartner(models.Model):
    _inherit = 'res.partner'

    l10n_be_bce_synced = fields.Boolean(
        string="BCE Synchronization",
        copy=False,
        help="Update this company every day with the data of the Crossroads Bank for Enterprises (BCE/KBO).",
    )
    l10n_be_bce_last_sync = fields.Datetime(string="Last BCE Sync", readonly=True, copy=False)
    l10n_be_bce_legal_form_id = fields.Many2one(
        'l10n_be.bce.code',
        string="BCE Legal Form",
        copy=False,
        ondelete='restrict',
        domain=[('type', '=', 'legal_form')],
    )
    l10n_be_bce_legal_status_id = fields.Many2one(
        'l10n_be.bce.code',
        string="Legal Status",
        copy=False,
        ondelete='restrict',
        domain=[('type', '=', 'legal_status')],
        help="General status of the company, e.g. active or discontinued.",
    )
    # not mention in spec 
    l10n_be_bce_legal_situation_id = fields.Many2one(
        'l10n_be.bce.code',
        string="Legal Situation",
        copy=False,
        ondelete='restrict',
        domain=[('type', '=', 'legal_situation')],
        help="Detailed situation of the company, e.g. normal situation or bankruptcy.",
    )
    l10n_be_bce_nace_ids = fields.Many2many(
        'l10n_be.bce.code',
        relation='l10n_be_bce_nace_res_partner_rel',
        column1='partner_id',
        column2='code_id',
        string="NACEBEL Codes",
        copy=False,
        domain=[('type', '=', 'nace')],
    )
    # BCE only tells if a company is subject to VAT: the regime is chosen by the user
    l10n_be_bce_vat_regime = fields.Selection(
        selection=[
            ('ordinary', "Regular VAT Payer"),
            ('franchise', "Small Business Exemption"),
            ('mixed', "Mixed VAT Payer"),
            ('exempt', "Exempt"),
        ],
        string="VAT Regime",
        copy=False,
    )
    l10n_be_bce_holder_ids = fields.One2many('l10n_be.bce.holder', 'partner_id', string="BCE Holders")

    # not mention in spec 
    l10n_be_bce_establishment_number = fields.Char(
        string="Establishment Unit Number",
        copy=False,
        index='btree_not_null',
        help="BCE number of the establishment unit located at this address.",
    )

    l10n_be_is_bce_company = fields.Boolean(compute='_compute_l10n_be_is_bce_company')
    ubo_national_identifier = fields.Char(index='btree_not_null')
    l10n_be_bce_same_niss_partner_id = fields.Many2one(
        'res.partner',
        string="Partner with same NISS",
        compute='_compute_l10n_be_bce_same_niss_partner_id',
    )

    @api.depends('additional_identifiers', 'parent_id', 'is_company', 'country_id')
    def _compute_l10n_be_is_bce_company(self):
        # is_company is not set on the companies without VAT number, like many non-profit organizations,
        # and the contacts of a company have the same BCE number as their parent
        for partner in self:
            partner.l10n_be_is_bce_company = not partner.parent_id and (
                partner._get_additional_identifier('BE_EN')
                or (partner.is_company and partner.country_code == 'BE')
            )

    @api.depends('ubo_national_identifier', 'is_company', 'company_id')
    def _compute_l10n_be_bce_same_niss_partner_id(self):
        # same behavior as same_vat_partner_id: archived contacts and contacts of any user are considered
        Partner = self.with_context(active_test=False).sudo()
        for partner in self:
            niss = (partner.ubo_national_identifier or '').strip()
            if not niss or partner.is_company:
                partner.l10n_be_bce_same_niss_partner_id = False
                continue
            candidates = [niss]
            digits = re.sub(r'[\s.-]', '', niss)
            if re.fullmatch(r'\d{11}', digits):
                candidates += [
                    digits,
                    f"{digits[:2]}.{digits[2:4]}.{digits[4:6]}-{digits[6:9]}.{digits[9:]}",
                ]
            domain = [('ubo_national_identifier', 'in', candidates), ('is_company', '=', False)]
            if partner.company_id:
                domain.append(('company_id', 'in', [False, partner.company_id.id]))
            if partner._origin.id:
                domain.append(('id', '!=', partner._origin.id))
            partner.l10n_be_bce_same_niss_partner_id = Partner.search(domain, limit=1)

    def action_l10n_be_bce_fetch(self):
        """Fetch the selected companies from BCE, and keep them synchronized."""
        companies = self.filtered(
            lambda partner: not partner.parent_id and partner._get_additional_identifier('BE_EN'),
        )
        if not companies:
            raise UserError(self.env._("Only Belgian companies with a BCE/KBO number can be fetched. Set the country to Belgium and enter the number first."))
        #check an user is allowed to edit these contacts before contact BCE
        companies.check_access('write')
        client = BceClient(self.env.company)
        breakpoint()
        fetched = self.browse()
        errors = []
        for partner in companies:
            try:
                partner._l10n_be_bce_sync(client)
            except (BceAccountError, BceUnavailableError) as error:  # the next requests would fail too
                errors.append(str(error))
                break
            except BceError as error:
                errors.append(f"{partner.display_name}: {error}")
            else:
                fetched += partner
        if not fetched:
            raise UserError('\n'.join(errors))
        if len(self) == 1:
            title = self.env._("Company fetched from BCE/KBO")
        else:
            title = self.env._(
                "%(count)s of the %(total)s selected contacts fetched from BCE/KBO", count=len(fetched), total=len(self),
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': '\n'.join(errors),
                'type': 'warning' if errors else 'success',
                'sticky': bool(errors),
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def _l10n_be_bce_sync(self, client):
        """Update the company with its BCE data. Nothing is written if a request fails."""
        self.ensure_one()
        number = self._get_additional_identifier('BE_EN')
        enterprise = client.get_enterprise(number)
        breakpoint()
        if enterprise is None:
            raise BceError(self.env._("The number %s was cancelled by BCE.", number))
        addresses = self._l10n_be_bce_get_addresses_without_number()
        establishments = client.get_establishments(number) if addresses else []

        codes = self.env['l10n_be.bce.code']._get_or_create_from_bce([
            ('legal_status', enterprise['status']),
            *([('legal_form', enterprise['legal_form'])] if enterprise['legal_form'] else []),
            *([('legal_situation', enterprise['situation'])] if enterprise['situation'] else []),
            *(('nace', nace) for nace in enterprise['nace']),
            *(('function', holder['function']) for holder in enterprise['holders']),
        ])
        vals = {
            'l10n_be_bce_synced': True,
            'l10n_be_bce_last_sync': fields.Datetime.now(),
            'l10n_be_bce_legal_status_id': codes['legal_status', enterprise['status']['code'], None].id,
            'l10n_be_bce_nace_ids': [Command.set([
                codes['nace', nace['code'], nace['nace_version']].id for nace in enterprise['nace']
            ])],
        }
        if enterprise['legal_form']:
            legal_form = codes['legal_form', enterprise['legal_form']['code'], None]
            vals['l10n_be_bce_legal_form_id'] = legal_form.id
            # only when it changes, as the name depends on the language of the user
            if legal_form != self.l10n_be_bce_legal_form_id or not self.equity_legal_form:
                vals['equity_legal_form'] = legal_form.name
        if enterprise['situation']:
            vals['l10n_be_bce_legal_situation_id'] = codes['legal_situation', enterprise['situation']['code'], None].id
        if enterprise['start_date']:
            vals['equity_formation_date'] = enterprise['start_date']
        self.write(vals)
        self._l10n_be_bce_update_holders(enterprise['holders'], codes)
        self._l10n_be_bce_update_establishments(addresses, establishments)

    def _l10n_be_bce_update_holders(self, holders, codes):
        """Create and update the holders, without losing the contacts linked by the user."""
        self.ensure_one()
        existing_holders = {
            (holder.function_id, holder.name, holder.enterprise_number or None, holder.start_date or None): holder
            for holder in self.l10n_be_bce_holder_ids
        }
        contacts = self._l10n_be_bce_get_companies_by_number({
            holder['enterprise_number'] for holder in holders if not holder['name'] and holder['enterprise_number']
        })
        received_holders = self.env['l10n_be.bce.holder']
        vals_by_key = {}
        for holder in holders:
            number = holder['enterprise_number']
            function = codes['function', holder['function']['code'], None]
            name = holder['name'] or number or self.env._("Unknown")
            end_date = holder['end_date'] or False
            representative_name = holder['representative'] or False
            contact = contacts.get(number) if not holder['name'] else None
            record = existing_holders.get((function, name, number, holder['start_date']))
            if record:
                received_holders += record
                if record.end_date != end_date:
                    record.end_date = end_date
                if record.representative_name != representative_name:
                    record.write({'representative_name': representative_name, 'representative_id': False})
                if contact and not record.holder_id:
                    record.holder_id = contact
                continue
            vals_by_key[function, name, number, holder['start_date']] = {
                'partner_id': self.id,
                'name': name,
                'holder_id': contact.id if contact else False,
                'enterprise_number': number,
                'function_id': function.id,
                'representative_name': representative_name,
                'start_date': holder['start_date'],
                'end_date': end_date,
            }
        # BCE does not send the former holders, nor the day they left
        (self.l10n_be_bce_holder_ids - received_holders).filtered(
            lambda holder: not holder.end_date,
        ).end_date = fields.Date.context_today(self)
        self.env['l10n_be.bce.holder'].create(list(vals_by_key.values()))

    def _l10n_be_bce_get_companies_by_number(self, numbers):
        """Return the existing company contacts that `self` can be linked to, by BCE number."""
        if not numbers:
            return {}
        query = self._search([
            ('parent_id', '=', False),
            ('company_id', 'in', [False, *self.company_id.ids]),
        ], order='id DESC')
        query.add_where(SQL(
            "%s ->> 'BE_EN' IN %s", self._field_to_sql(self._table, 'additional_identifiers'), tuple(numbers),
        ))
        # the oldest contact comes last, and is kept in case of duplicates
        return {partner._get_additional_identifier('BE_EN'): partner for partner in self.browse(query)}

    def _l10n_be_bce_get_addresses_without_number(self):
        """Return the addresses that could be an establishment unit of the company."""
        self.ensure_one()
        return self.child_ids.filtered(lambda child: (
            child.type != 'contact'
            and not child.l10n_be_bce_establishment_number
            and child.street
            and child.zip
            and child.country_code in (False, 'BE')
        ))

    def _l10n_be_bce_update_establishments(self, addresses, establishments):
        """Set the number of the establishment units on the existing addresses.
        An address is skipped if there is any doubt: several units or several contacts at the same place.
        """
        if not addresses or not establishments:
            return
        used_numbers = set(self.with_context(active_test=False).child_ids.mapped('l10n_be_bce_establishment_number'))
        addresses_by_key = addresses.grouped(lambda address: (
            address.zip.strip(), self._l10n_be_bce_normalize_street(f"{address.street} {address.street2 or ''}"),
        ))
        matches = {}
        for establishment in establishments:
            keys = {
                (establishment['zip'], self._l10n_be_bce_normalize_street(street))
                for street in establishment['streets']
            }
            for key in keys & addresses_by_key.keys():
                matches.setdefault(key, set()).add(establishment['number'])
        for key, numbers in matches.items():
            address = addresses_by_key[key]
            if len(address) == 1 and len(numbers) == 1 and not numbers & used_numbers:
                address.l10n_be_bce_establishment_number = next(iter(numbers))

    @api.model
    def _l10n_be_bce_normalize_street(self, street):
        """Return the words and numbers of a street: "Rue Haute, 3 bte 12" is the same as "rue haute 3 / 12"."""
        # BCE adds the former municipality to some streets: Route de Louvain-la-Neuve(BL)
        street = re.sub(r'\([^)]*\)', ' ', street)
        words = re.findall(r'\d+|[^\W\d_]+', remove_accents(street).lower())
        return tuple(word.lstrip('0') or word for word in words if word not in BOX_WORDS)
