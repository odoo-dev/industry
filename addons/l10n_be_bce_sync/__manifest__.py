# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': "Belgium - BCE Integration",
    'version': '1.0',
    'countries': ['be'],
    'category': 'Accounting/Localizations',
    'summary': "Synchronize your Belgian clients with the Crossroads Bank for Enterprises (BCE/KBO)",
    'description': """
Belgium - BCE Integration
=========================
Synchronize Belgian company information with the Crossroads Bank for Enterprises (BCE/KBO).
    """,
    'author': 'Odoo S.A.',
    'depends': [
        'databases',
        'documents',
        'contacts',
        'equity',
        'project',
    ],
    'auto_install': True,
    'data': [
        'security/ir.access.csv',
        'views/res_config_settings_views.xml',
        'views/res_partner_views.xml',
    ],
    'license': 'OEEL-1',
}
