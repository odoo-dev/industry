# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Convert the replies of BCE into simple dicts.

A code is a dict with its ``code`` and its ``names`` by language: ``{'code': '610', 'names': {'fr': ..., 'nl': ...}}``.
"""
from datetime import date

# BCE gives no legal form to the natural persons
NATURAL_PERSON = {'code': 'EPP', 'names': {'fr': "Personne physique", 'nl': "Natuurlijk persoon"}}
# function of the person representing a company that holds another function
PERMANENT_REPRESENTATIVE_CODE = '10003'


def parse_enterprise(enterprise) -> dict:
    situation = enterprise.JuridicalSituation
    return {
        'number': _format_number(enterprise.Number),
        'legal_form': _parse_legal_form(enterprise),
        'status': _parse_code(situation.Status),
        'situation': _parse_code(situation) if situation.Code else None,
        'start_date': enterprise.Period.Begin,
        'nace': _parse_nace(enterprise.Activity),
        'holders': _parse_holders(enterprise.Function),
    }


def parse_establishment(establishment) -> dict:
    """The street is returned in all its languages, with the house number and the box."""
    address = establishment.Address
    return {
        'number': _format_number(establishment.EstablishmentNumber),
        'zip': address.Zipcode,
        'streets': [
            ' '.join(filter(None, [street.Value, address.HouseNumber, address.Box]))
            for street in address.Street.Description
        ],
    }


def _format_number(number) -> str | None:
    # the numbers are received as integers, without their leading zero
    return str(number).zfill(10) if number else None


def _parse_code(element) -> dict:
    return {
        'code': element.Code,
        'names': {description.Language: description.Value for description in element.Description},
    }


def _parse_legal_form(enterprise) -> dict | None:
    if enterprise.TypeOfEnterprise == 'EPP':
        return NATURAL_PERSON
    if not (legal_form := enterprise.JuridicalForm):
        return None
    # the form to consider since the reform of the companies code: a SPRL is now a SRL
    return _parse_code(legal_form.JuridicalFormCAC or legal_form)


def _parse_nace(activities) -> list[dict]:
    """Return the activities in the newest NACEBEL version of each group (VAT, social security, ...).
    The groups are not all converted to the last version.
    """
    newest_versions = {}
    for activity in activities:
        group = activity.ActivityGroupAdministration.ActivityGroup
        newest_versions[group] = max(newest_versions.get(group, ''), activity.Version)
    nace = {}
    for activity in activities:
        if activity.Version == newest_versions[activity.ActivityGroupAdministration.ActivityGroup]:
            nace[activity.Version, activity.Code] = {**_parse_code(activity), 'nace_version': activity.Version}
    return list(nace.values())


def _parse_holders(functions) -> list[dict]:
    """Return the holders, with the permanent representative on the companies they represent.
    BCE sends the representatives as separate functions, with the number of the represented company.
    """
    holders = [_parse_holder(function) for function in functions]
    companies = {holder['enterprise_number'] for holder in holders if not holder['name']}
    representatives = {}
    others = []
    # the current representative comes last, to replace the former ones
    for holder in sorted(holders, key=lambda h: (not h['end_date'], h['start_date'] or date.min)):
        if (
            holder['name']
            and holder['function']['code'] == PERMANENT_REPRESENTATIVE_CODE
            and holder['enterprise_number'] in companies
        ):
            representatives[holder['enterprise_number']] = holder['name']
        else:
            others.append(holder)
    for holder in others:
        holder['representative'] = representatives.get(holder['enterprise_number']) if not holder['name'] else None
    return others


def _parse_holder(function) -> dict:
    person = function.Person
    syndic = function.ProfessionalSyndic
    return {
        'function': _parse_code(function.FunctionCAC or function),
        # None if the function is held by a company
        'name': f"{person.GivenName or ''} {person.Surname or ''}".strip() if person else None,
        'enterprise_number': _format_number(function.EnterpriseNumber or (syndic and syndic.EnterpriseNumber)),
        'start_date': function.Period.Begin,
        'end_date': function.StrikingOff or function.Period.End,
    }
