# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.tools import file_open
from odoo.tools.zeep import Transport

from odoo.addons.base.tests.common import BaseCommon
from odoo.addons.l10n_be_bce_sync.tools.bce_client import ENDPOINTS


class BceCommon(BaseCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({
            'l10n_be_bce_username': 'bce_user',
            'l10n_be_bce_password': 'bce_secret',
            'l10n_be_bce_mode': 'test',
        })

    def setUp(self):
        super().setUp()
        self.loaded_urls = []
        self.load_error = None  # exception raised instead of downloading the WSDL
        self.wsdl_content = None  # content received instead of the WSDL

        def load(transport, url):
            """Return the copy of the WSDL and its schemas, instead of downloading them from BCE."""
            self.loaded_urls.append(url)
            if self.load_error:
                raise self.load_error
            if self.wsdl_content is not None:
                return self.wsdl_content
            filename = 'wsKBOPub.wsdl' if url.endswith('?wsdl') else url.rpartition('/')[2]
            with file_open(f'l10n_be_bce_sync/tests/files/wsdl/{filename}', 'rb') as file:
                # each server gives its own address
                return file.read().replace(ENDPOINTS['production'].encode(), url.partition('?')[0].encode())

        self.startPatcher(patch.object(Transport, 'load', load))
