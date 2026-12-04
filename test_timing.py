#!/usr/bin/env python3
"""Summarize the duration of industry tests.

Used by the ``test_industry`` command (``--test-timing``) and by
``run_industry.sh -T``. When run as a script, it reads an Odoo log
produced with ``--log-handler=odoo.tests.stats:DEBUG``, which ends with a
"Detailed Tests Report", and prints the same summary.

    test_timing.py <logfile> [--name NAME] [--top N] [--csv PATH] [--test-time SECONDS]
"""
import argparse
import collections
import csv
import re
import sys
from typing import NamedTuple


class Stat(NamedTuple):
    time: float = 0.0
    queries: int = 0


def _module_of(test_id):
    # odoo.addons.<module>.tests.<file>.<Class>.<method>
    parts = test_id.split('.')
    return parts[2] if test_id.startswith('odoo.addons.') and len(parts) > 2 else parts[0]


def format_summary(timings, top=20):
    """Build the summary lines.

    ``timings`` maps a name (industry module) to a dict with:
      - ``stats``: {test_id: Stat} for every test that ran
      - ``test_time``: wall-clock time of the test run
      - ``install_time`` (optional): wall-clock time of the install
      - ``module_stats`` (optional): {test_module: Stat}, overrides the
        per-module totals computed from ``stats`` (e.g. to include setUpClass)

    Returns ``(lines, all_tests)`` where ``all_tests`` is a list of
    ``(time, queries, name, test_id)`` sorted slowest first.
    """
    lines = ['Industry test timing summary:']
    all_tests = []
    total_install = total_test = total_count = 0
    has_install = any(t.get('install_time') is not None for t in timings.values())

    def head(name, timing, count):
        install = timing.get('install_time')
        install = f"install: {install:8.2f}s  " if install is not None else (' ' * 20 if has_install else '')
        return f"  {name:<40} {install}tests: {timing['test_time']:8.2f}s  ({count} tests)"

    for name, timing in sorted(timings.items(), key=lambda item: -item[1]['test_time']):
        stats = timing['stats']
        counts = collections.Counter()
        per_module = collections.defaultdict(float)
        for test_id, stat in stats.items():
            module = _module_of(test_id)
            counts[module] += 1
            per_module[module] += stat.time
            all_tests.append((stat.time, stat.queries, name, test_id))
        for module, stat in (timing.get('module_stats') or {}).items():
            per_module[module] = stat.time
        total_install += timing.get('install_time') or 0
        total_test += timing['test_time']
        total_count += len(stats)
        lines.append(head(name, timing, len(stats)))
        lines.extend(
            f"      {module:<36} {counts[module]:4d} tests {duration:8.2f}s"
            for module, duration in sorted(per_module.items())
        )
    if len(timings) > 1:
        lines.append(head('TOTAL', {'install_time': total_install if has_install else None, 'test_time': total_test}, total_count))
    all_tests.sort(reverse=True)
    if top:
        lines.append(f'Slowest {min(top, len(all_tests))} tests:')
        lines.extend(
            f"  {duration:8.2f}s {queries:7d} queries  [{name}] {test_id}"
            for duration, queries, name, test_id in all_tests[:top]
        )
    return lines, all_tests


def write_csv(path, all_tests):
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['industry', 'test', 'time', 'queries'])
        for duration, queries, name, test_id in all_tests:
            writer.writerow([name, test_id, f'{duration:.3f}', queries])


_REPORT_START = re.compile(r'odoo\.tests\.stats: Detailed Tests Report:')
_REPORT_LINE = re.compile(r'^\t(\S+): ([\d.]+)s (\d+) queries$')


def parse_detailed_report(lines):
    """Parse the "Detailed Tests Report" logged by OdooTestResult.log_stats.

    The report holds aggregated entries for each module, module.Class and
    module.Class.method. Returns ``(test_stats, module_stats)``: the leaf
    entries (methods) keyed by full test id, and the module-level totals.
    """
    entries = {}
    in_report = False
    for line in lines:
        line = line.rstrip('\n')
        if _REPORT_START.search(line):
            in_report = True
            continue
        if in_report:
            match = _REPORT_LINE.match(line)
            if match:
                key, duration, queries = match.groups()
                entries[key] = Stat(float(duration), int(queries))
                continue
            in_report = False
    module_stats = {key: stat for key, stat in entries.items() if '.' not in key}
    keys = sorted(entries)
    test_stats = {
        f"odoo.addons.{key.split('.', 1)[0]}.tests.{key.split('.', 1)[1]}": stat
        for i, (key, stat) in enumerate(sorted(entries.items()))
        if '.' in key and not (i + 1 < len(keys) and keys[i + 1].startswith(key + '.'))
    }
    return test_stats, module_stats


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('logfile', help="Odoo log file ('-' for stdin)")
    parser.add_argument('--name', default='industry', help='Label of this run in the summary')
    parser.add_argument('--top', type=int, default=20, help='Number of slowest tests to list (0 to disable)')
    parser.add_argument('--csv', help='Write the duration of every test to this CSV file')
    parser.add_argument('--test-time', type=float, help='Wall-clock duration of the test run (default: sum of module times)')
    args = parser.parse_args()

    if args.logfile == '-':
        test_stats, module_stats = parse_detailed_report(sys.stdin)
    else:
        with open(args.logfile, encoding='utf-8', errors='replace') as f:
            test_stats, module_stats = parse_detailed_report(f)
    if not test_stats:
        sys.exit("test_timing: no 'Detailed Tests Report' found (run Odoo with --log-handler=odoo.tests.stats:DEBUG)")

    test_time = args.test_time if args.test_time is not None else sum(s.time for s in module_stats.values())
    lines, all_tests = format_summary(
        {args.name: {'stats': test_stats, 'module_stats': module_stats, 'test_time': test_time}},
        args.top,
    )
    print('\n'.join(lines))  # noqa: T201
    if args.csv:
        write_csv(args.csv, all_tests)
        print(f'Test timings written to {args.csv}')  # noqa: T201


if __name__ == '__main__':
    main()
