import ast
import logging
import optparse
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time

from odoo.cli.command import Command
from odoo.modules import db
from odoo.modules.registry import Registry
from odoo.service import server
from odoo.tools import config

from odoo import api
from odoo.addons.base_automation.models import base_automation

sys.path.append(pathlib.Path(__file__).parent.parent.parent.parent.as_posix())
import utils
from test_timing import format_summary, write_csv

_logger = logging.getLogger(__name__)

ROOT_PATH = pathlib.Path(__file__).parent.parent.parent.parent


def job_log_level(status, duration):
    return (logging.ERROR if status != 'done'
        else logging.WARNING if duration > 10
        else logging.INFO if duration > 1
        else logging.DEBUG)


base_automation.job_log_level = job_log_level


def get_industry_db_name(industry_module):
    with open(utils.IndustryUtils().get_manifest(industry_module), encoding="utf-8") as f:
        display_name = ast.literal_eval(f.read()).get('name') or industry_module
    db_name = re.sub(r'[^a-zA-Z0-9]+', '_', display_name).strip('_') or industry_module
    return db_name


def duplicate(db_original_name, db_name):
    _logger.info("Duplicate database `%s` to `%s`.", db_original_name, db_name)
    subprocess.run(["createdb", db_name, "-T", db_original_name], check=True)

    from_fs = config.filestore(db_original_name)
    to_fs = config.filestore(db_name)
    if os.path.exists(from_fs) and not os.path.exists(to_fs):
        shutil.copytree(from_fs, to_fs, dirs_exist_ok=True)


class Test_Industry(Command):
    def run(self, args):
        parser = config.parser
        group = optparse.OptionGroup(parser, "Industry Configuration")
        group.add_option('--all', dest='all', action='store_true', help='Install all industry modules found in the industry folder')
        group.add_option('--industries', dest='industries', help='List of industry modules to install')
        group.add_option('--singledb', dest='singledb', help='Duplicate the database and loads each industry module in its own database')
        group.add_option('--drop-if-exists', dest='drop_if_exists', action='store_true', help='Dropdb if it already exists')
        group.add_option('--industry-demo', dest='industry_demo', action='store_true', help='Load industry modules with demo data')
        group.add_option('--test-timing', dest='test_timing', action='store_true', help='Collect the duration of every test and log a summary at the end')
        group.add_option('--test-timing-top', dest='test_timing_top', type='int', help='Number of slowest tests listed in the timing summary (default: 20, 0 to disable)')
        group.add_option('--test-timing-csv', dest='test_timing_csv', help='Also write the duration of every test to this CSV file (implies --test-timing)')

        parser.add_option_group(group)
        config.parse_config(['--no-http'] + args, setup_logging=True)
        if config.get('all'):
            industry_modules = sorted([p.name for p in (ROOT_PATH).iterdir() if p.is_dir() and (p / '__manifest__.py').exists()])
        else:
            industry_modules = (config['industries'] or '').split(',')
        if not industry_modules:
            raise ValueError("You must provide industry modules to install using --industries=industry_module or use --all")
        config['init'] = []
        test_enable = config['test_enable']
        config['test_enable'] = False
        test_tags = config['test_tags']
        if test_tags == "+standard" and test_enable:
            test_tags = None
        config['test_tags'] = ''
        os.environ['ODOO_REGISTRY_LRU_SIZE'] = str(1)  # don't keep all registry in memory, and ensure a single registry when running tests

        test_timing = bool(test_enable and (config.get('test_timing') or config.get('test_timing_csv')))
        if test_timing:
            # OdooTestResult only records per-test stats when this logger is enabled
            stats_logger = logging.getLogger('odoo.tests.stats')
            if not stats_logger.isEnabledFor(logging.INFO):
                stats_logger.setLevel(logging.INFO)
        timings = {}

        init_db = config["db_name"][0]
        registry = None

        if test_enable:
            from odoo.tests.result import OdooTestResult  # noqa: PLC0415

        for industry_module in industry_modules:
            try:
                install = True
                target_db = str(init_db)
                if not config.get('singledb'):
                    target_db += '-' + get_industry_db_name(industry_module)
                    if db.exist(target_db):
                        if config.get('drop_if_exists'):
                            db.drop(target_db)
                        elif test_enable:
                            _logger.info('Database %s already exists, skipping industry module install%s', target_db, industry_module)
                            install = False
                        else:
                            raise ValueError(f"Database {target_db} already exists, use --drop-if-exists to drop it before installing the industry module {industry_module}")
                    if install:
                        duplicate(init_db, target_db)
                threading.current_thread().dbname = target_db
                install_start = time.monotonic()
                registry = Registry(target_db)
                if install:
                    with registry.cursor() as cr:
                        env = api.Environment(cr, api.SUPERUSER_ID, {})
                        with_demo = config.get('industry_demo') or config['with_demo']
                        _logger.info('Loading module %s into database %s %s', industry_module, target_db, with_demo and 'with demo data' or '')
                        zip_content = utils.IndustryUtils().get_zip(industry_module)
                        env['ir.module.module'].with_context(data_module=True)._import_zipfile(zip_content, force=False, with_demo=with_demo)
                        env.cr.commit()
                install_time = time.monotonic() - install_start
                if test_enable:
                    try:
                        config['test_enable'] = True
                        registry._assertion_report = OdooTestResult()
                        test_modules = ['test_generic']
                        test_industry_name = f'test_{industry_module}'
                        if (ROOT_PATH / "tests" / test_industry_name).exists():
                            test_modules.append(test_industry_name)
                        with registry.cursor() as cr:
                            env = api.Environment(cr, api.SUPERUSER_ID, {})
                            modules = env['ir.module.module'].search([('name', 'in', test_modules), ('state', '!=', 'installed')])
                            if modules:
                                modules.button_immediate_install()
                        if test_tags:
                            config['test_tags'] = test_tags
                        else:
                            config['test_tags'] = ','.join([f"/{module}" for module in test_modules])

                        config['db_name'] = target_db
                        threading.current_thread()._testing_industry_module = industry_module
                        _logger.info('Running tests for industry module %s in database %s', industry_module, target_db)
                        test_start = time.monotonic()
                        server.start(preload=[target_db], stop=True)
                        if test_timing:
                            # preloading replaces the registry (and its test report)
                            report = Registry(target_db)._assertion_report
                            timings[industry_module] = {
                                'install_time': install_time,
                                'test_time': time.monotonic() - test_start,
                                'stats': dict(report.stats) if report else {},
                            }
                    finally:
                        config['test_enable'] = False
                        config['test_tags'] = ''
                        config['init'] = []
            except Exception:
                _logger.exception('Error while installing industry module %s', industry_module)

        if test_timing and timings:
            top = config.get('test_timing_top')
            lines, all_tests = format_summary(timings, 20 if top is None else top)
            _logger.info('\n'.join(lines))
            if config.get('test_timing_csv'):
                write_csv(config['test_timing_csv'], all_tests)
                _logger.info('Industry test timings written to %s', config['test_timing_csv'])
