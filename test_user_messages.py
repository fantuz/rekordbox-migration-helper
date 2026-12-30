"""Planned errors carry catalogue keys, so the page can translate them (#196)."""
import ast
import json
import re
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch

import app as application
import library_intelligence
from test_support import workspace_client
from user_message import UserMessage, UserText, fields

ROOT = Path(__file__).resolve().parent
CATALOGUE = json.loads((ROOT / 'static' / 'locales.json').read_text(encoding='utf-8'))['messages']
SOURCES = [p for p in ROOT.glob('*.py') if not p.name.startswith('test_')]
# These technical exceptions describe container probes and internal state codes.
# UI-facing ValueError, conflict and provider messages always require translations.
DIAGNOSTIC_EXCEPTIONS = {'ContainerInvalid', 'ContainerLimit', 'ContainerUnsupported', 'PacketProbeIncomplete', 'Unchecked'}
PLACEHOLDER = re.compile(r'\{([a-zA-Z][a-zA-Z0-9_]*)\}')
# Only these adapters pass a message argument through. Check text at the original call site.
PROGRESS_ADAPTERS = {'cloud_setup.py', 'dropbox_connector.py', 'file_workflow.py',
                     'google_drive_connector.py', 'native_export.py', 'onetagger_bridge.py', 'stems_report.py'}
# Functions that pass a title they received on to launch(); their callers' titles are checked instead.
TITLE_PASS_THROUGH = {('app.py', 'message'), ('cleanup_routes.py', 'label')}
MESSAGE_TYPES = ('UserMessage', 'UserText')


def report_messages(source):
    """Collect the server's summary fields and guidance, independently of the view's labels."""
    tree = ast.parse(source)
    constants = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
                 for target in node.targets if isinstance(target, ast.Name)}
    fields, guidance = set(), set()

    def collect(key, value):
        if key not in ('summary', 'basis', 'note'):
            return
        if isinstance(value, ast.Name) and value.id in constants:
            value = constants[value.id]
        if isinstance(value, ast.IfExp):
            collect(key, value.body)
            collect(key, value.orelse)
        elif key == 'summary' and isinstance(value, ast.Dict):
            fields.update(ast.literal_eval(field) for field in value.keys)
        elif key != 'summary' and isinstance(value, ast.Constant) and isinstance(value.value, str):
            guidance.add(value.value)
        else:
            raise AssertionError(f'Check the dynamic {key} translation at line {value.lineno}')

    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant):
                    collect(key.value, value)
        elif isinstance(node, ast.keyword):
            collect(node.arg, node.value)
    return fields, guidance


def job_texts(path):
    """Yield (line, 'title' or 'progress', text) for each job title and progress text in ``path``.

    ``text`` is None when the text is built at run time. A UserMessage is checked by its own test.
    A name stands for its value when it is assigned once in the function that uses it or at the top of
    the module, and is not a parameter of that function or of a function around it.
    """
    tree = ast.parse(path.read_text(encoding='utf-8'))
    functions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

    def assignments(body):
        found, pending = {}, list(body)
        while pending:
            node = pending.pop()
            if isinstance(node, functions):
                continue  # a nested function has its own scope
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                found.setdefault(node.targets[0].id, []).append(node.value)
            pending.extend(ast.iter_child_nodes(node))
        return {name: values[0] for name, values in found.items() if len(values) == 1}

    module = assignments(tree.body)
    # A module function whose every return is a UserMessage builds one; its keys are checked with the others.
    builders = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)
                and (returns := [n.value for n in ast.walk(node) if isinstance(n, ast.Return)])
                and all(isinstance(value, ast.Call) and getattr(value.func, 'id', None) in MESSAGE_TYPES for value in returns)}

    def texts(node, scopes):
        def resolve(name):
            for parameters, values in scopes:
                if name in parameters:
                    return None
                if name in values:
                    return values[name]
            return module.get(name)

        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.IfExp):
            return texts(node.body, scopes) + texts(node.orelse, scopes)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'prefixed':
            return texts(node.args[1], scopes)
        if path.name in PROGRESS_ADAPTERS and isinstance(node, ast.Name) and node.id == 'message' and any(
                'message' in parameters for parameters, _ in scopes):
            return []
        if path.name == 'native_export.py' and isinstance(node, ast.Attribute) and node.attr == 'message':
            return []
        if isinstance(node, ast.Call) and getattr(node.func, 'id', None) in (*MESSAGE_TYPES, *builders):
            return []
        if isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'CloudProgress' and len(node.args) > 1:
            return texts(node.args[1], scopes)  # the phase; the page translates it
        if isinstance(node, ast.Name) and resolve(node.id) is not None:
            return texts(resolve(node.id), scopes)
        table = node.value if isinstance(node, ast.Subscript) else node.func.value if (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'get') else None
        if isinstance(table, ast.Name) and isinstance(module.get(table.id), ast.Dict):
            default = texts(node.args[1], scopes) if isinstance(node, ast.Call) and len(node.args) > 1 else []
            return [text for value in module[table.id].values for text in texts(value, scopes)] + default
        return [None]

    def visit(node, scopes):
        if isinstance(node, functions):
            arguments = node.args
            parameters = {a.arg for a in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)}
            parameters |= {a.arg for a in (arguments.vararg, arguments.kwarg) if a}
            body = node.body if isinstance(node.body, list) else [node.body]
            scopes = [(parameters, assignments(body)), *scopes]
        if isinstance(node, ast.Call) and len(node.args) >= 2:
            name = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None) or ''
            kind = None
            if name in ('launch', 'launch_report'):
                passed = isinstance(node.args[1], ast.Name) and (path.name, node.args[1].id) in TITLE_PASS_THROUGH
                kind = None if passed else 'title'
            elif name == '_ByteProgress':
                for text in texts(node.args[-1], scopes):
                    yield node.lineno, 'progress', text
            elif name.lower().endswith('progress') and name != 'CloudProgress' and len(node.args) == 2:
                kind = 'progress'
            if kind:
                for text in texts(node.args[1], scopes):
                    yield node.lineno, kind, text
        for child in ast.iter_child_nodes(node):
            yield from visit(child, scopes)

    yield from visit(tree, [])


class UserMessageTests(unittest.TestCase):
    def test_export_prefix_preserves_the_step_key_and_clears_with_the_next_message(self):
        task = {}
        step = UserText('Independently verifying written {kind}', kind='XML')
        application.set_task_message(task, UserText.prefixed('XML · ', step))
        self.assertEqual(task, {'message': 'XML · Independently verifying written XML',
                                'message_prefix': 'XML · ', 'message_key': step.key, 'message_params': {'kind': 'XML'}})
        application.set_task_message(task, UserText.prefixed('ZIP · ', 'Copying backup data'))
        self.assertEqual(task['message_key'], 'Copying backup data')
        self.assertEqual(task['message_params'], {})
        application.set_task_message(task, 'Complete')
        self.assertEqual(task, {'message': 'Complete'})

    def test_progress_text_is_a_string_with_a_key(self):
        text = UserText('Checking local files: {done} / {total}', done=3, total=40)
        self.assertIsInstance(text, str)
        self.assertEqual(text, 'Checking local files: 3 / 40')
        self.assertIn('3 / 40', text)  # code that reads progress text as a string keeps working
        self.assertEqual(fields(text, 'message'), {'message_key': 'Checking local files: {done} / {total}',
                                                   'message_params': {'done': 3, 'total': 40}})
        self.assertEqual(fields('Checking local files', 'message'), {})
        with self.assertRaises(TypeError):
            UserText('{count} items')

    def test_text_and_fields(self):
        error = UserMessage('{count} XML track IDs are absent from the backup. Select a matching pair.', count=3)
        self.assertEqual(str(error), '3 XML track IDs are absent from the backup. Select a matching pair.')
        self.assertEqual(fields(error, 'error'), {'error_key': error.key, 'error_params': {'count': 3}})
        self.assertEqual(fields(ValueError('plain'), 'error'), {})
        with self.assertRaises(TypeError):
            UserMessage('{count} items')

    def test_http_error_and_job_failure_carry_the_key(self):
        error = UserMessage('The source {kind} file has moved or is unavailable. Restore its recorded location.', kind='XML')
        with application.app.test_request_context('/'):
            body, status = application.bad(error)
        self.assertEqual(status, 400)
        self.assertEqual(body.json['error_key'], error.key)
        self.assertEqual(body.json['error_params'], {'kind': 'XML'})
        failure = application.job_failure('Import', error)
        self.assertEqual((failure['message_key'], failure['message_params']), (error.key, {'kind': 'XML'}))
        self.assertNotIn('message_key', application.job_failure('Import', ValueError('Unknown track')))

    def test_progress_text_with_counts_carries_its_key_only_while_shown(self):
        # A progress text with counts reaches the page as a key and numbers, so the locked progress
        # dialog can show it in the chosen language (#196). A later plain text, or the end of the job,
        # must not leave the old key behind, or the page would show a stale message.
        class Pool:
            def submit(self, work):
                self.work = work

        seen = {}
        with ExitStack() as stack:
            for name in ('tasks', 'task_controls', 'pool_jobs'):
                stack.enter_context(patch.object(application, name, {}))
            stack.enter_context(patch.object(application.TEMPORARY, 'operation', side_effect=nullcontext))
            client = workspace_client(application)

            def work(progress):
                progress(10, UserText('Checking local files: {done} / {total}', done=1200, total=33000))
                seen['counting'] = client.get('/api/tasks/' + job).json
                progress(50, 'Checking local file health')
                seen['plain'] = client.get('/api/tasks/' + job).json
                progress(60, UserText('Checking local files: {done} / {total}', done=2, total=3))
                raise ValueError('Unknown track')

            pool = Pool()
            job = application.launch(work, 'Checking local file health', pool)
            pool.work()
            seen['failed'] = client.get('/api/tasks/' + job).json
        counting = seen['counting']
        self.assertEqual(counting['message'], 'Checking local files: 1200 / 33000')
        self.assertEqual((counting['message_key'], counting['message_params']),
                         ('Checking local files: {done} / {total}', {'done': 1200, 'total': 33000}))
        self.assertEqual(seen['plain']['message'], 'Checking local file health')
        self.assertNotIn('message_key', seen['plain'])
        self.assertEqual((seen['failed']['status'], seen['failed']['message']), ('error', 'Unknown track'))
        self.assertNotIn('message_key', seen['failed'])

    def test_every_user_message_key_is_translated_with_matching_placeholders(self):
        problems = []
        for path in SOURCES:
            source = path.read_text(encoding='utf-8')
            names = set(re.findall(r"^([A-Z_]+)\s*=\s*(['\"])(.*)\2\s*$", source, re.M))
            constants = {name: text for name, _, text in names}
            for match in re.finditer(r"User(?:Message|Text)\(\s*(?:(['\"])((?:(?!\1).)*)\1|([A-Z_]+))", source):
                key = match.group(2) if match.group(2) is not None else constants.get(match.group(3))
                if key is None:
                    continue
                entry = CATALOGUE.get(key)
                if entry is None:
                    problems.append((path.name, key, 'missing'))
                    continue
                for language, text in entry.items():
                    if set(PLACEHOLDER.findall(text)) != set(PLACEHOLDER.findall(key)):
                        problems.append((path.name, key, language))
        self.assertEqual(problems, [])

    def test_server_summary_and_basis_texts_are_translated(self):
        static = ROOT / 'static'
        labels = re.search(r'labSummaryLabels=Object\.freeze\(\{(.*?)\}\)',
                           (static / 'lab.js').read_text(encoding='utf-8'), re.S).group(1)
        mapping = {key: text for key, _, text in re.findall(r"""(\w+)\s*:\s*(['"])(.*?)\2""", labels)}
        self.assertFalse(set(mapping.values()) - CATALOGUE.keys())
        # History adapts the flat list response to labSummary; Intelligence sends nested summaries.
        history = (static / 'history.js').read_text(encoding='utf-8')
        fields = {key for body in re.findall(r'labSummary\(\{(.*?)\}\)', history, re.S)
                  for key in re.findall(r'(?:^|,)\s*(\w+)\s*:', body)}
        self.assertTrue({'saved_sessions', 'saved_entries', 'track_order_captured'} <= fields)
        self.assertFalse(fields - mapping.keys())
        for name in ('library_intelligence.py', 'history_browser.py'):
            with self.subTest(name=name):
                fields, guidance = report_messages((ROOT / name).read_text(encoding='utf-8'))
                self.assertTrue(guidance)
                self.assertFalse(guidance - CATALOGUE.keys())
                self.assertFalse(fields - mapping.keys())

        # The comparison views translate the numeric top-level fields with underscores replaced.
        snapshot = {'tracks': [{'id': 'one'}]}
        for report in (library_intelligence.evolution(snapshot, snapshot),
                       library_intelligence.duplicate_impact(snapshot, {'one'})):
            captions = {key.replace('_', ' ') for key, value in report.items() if type(value) in (int, float)}
            self.assertTrue(captions)
            self.assertFalse(captions - CATALOGUE.keys())

    def test_report_inventory_includes_new_fields_and_both_guidance_branches(self):
        source = """DEFAULT = 'A guide'
report = {"summary": {'unmapped_field': count}, "basis": DEFAULT if available else "No guide"}
other = dict(note="Use the saved order")
"""
        self.assertEqual(report_messages(source),
                         ({'unmapped_field'}, {'A guide', 'No guide', 'Use the saved order'}))

    def test_route_errors_and_notes_have_catalogue_entries(self):
        # Include Conflict exceptions, both arms of a conditional and named messages.
        missing = []
        for path in ROOT.glob('*_routes.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            constants = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
                         for target in node.targets if isinstance(target, ast.Name)}
            def check(expr):
                if isinstance(expr, ast.IfExp):
                    check(expr.body)
                    check(expr.orelse)
                elif isinstance(expr, ast.Name) and expr.id in constants:
                    check(constants[expr.id])
                elif isinstance(expr, ast.Constant) and isinstance(expr.value, str):
                    if expr.value and expr.value not in CATALOGUE:
                        missing.append((path.name, expr.lineno, expr.value))
                elif isinstance(expr, (ast.JoinedStr, ast.BinOp)):
                    missing.append((path.name, expr.lineno, 'Use UserMessage with named parameters'))

            for node in ast.walk(tree):
                if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args:
                    check(node.exc.args[0])
                elif isinstance(node, ast.keyword) and node.arg in {'error', 'message', 'note'}:
                    check(node.value)
                elif isinstance(node, ast.Dict):
                    for key, value in zip(node.keys, node.values):
                        if isinstance(key, ast.Constant) and key.value in {'error', 'message', 'note'}:
                            check(value)
        self.assertEqual(missing, [])

    def test_job_titles_and_progress_text_are_translated(self):
        # The locked progress dialog shows a job's title, then each progress text (#196). Every literal
        # one needs a catalogue entry. Runtime values must be passed as parameters.
        missing, built = [], []
        for path in SOURCES:
            for line, kind, text in job_texts(path):
                if text is None:
                    built.append((path.name, line, kind))
                elif text not in CATALOGUE:
                    missing.append((path.name, line, text))
        self.assertEqual(missing, [], 'Add these job titles and progress texts to static/locales.json.')
        self.assertEqual(built, [], 'Use a literal or UserText for a job title or progress text.')

    def test_job_text_scanner_reads_branches_constants_and_tables(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sample.py'
            path.write_text("TITLE = 'Checking A'\nTITLES = {'b': 'Checking B'}\n"
                            "def route(kind, applying, owner, n):\n"
                            "    owner.launch(work, TITLE)\n"
                            "    launch(work, 'Checking C' if applying else 'Checking D')\n"
                            "    launch(work, TITLES[kind])\n"
                            "    title = TITLES.get(kind, 'Checking H')\n"
                            "    launch(work, title)\n"
                            "    def work(progress):\n"
                            "        progress(10, 'Reading E')\n"
                            "        progress(20, f'Reading {n}')\n"
                            "        progress(30, UserText('Reading {count}', count=n))\n"
                            "        report_progress(40, 'Reading F' if n else UserMessage('Reading G'))\n",
                            encoding='utf-8')
            found = sorted(((kind, text) for _, kind, text in job_texts(path)), key=lambda item: (item[0], item[1] or ''))
        self.assertEqual(found, [('progress', None), ('progress', 'Reading E'), ('progress', 'Reading F'),
                                 ('title', 'Checking A'), ('title', 'Checking B'), ('title', 'Checking B'),
                                 ('title', 'Checking C'), ('title', 'Checking D'), ('title', 'Checking H')])

    def test_literal_server_errors_are_translated(self):
        # Inspect actual string values, including multiline calls and adjacent Python literals.
        missing = []
        fields = {'error', 'message', 'note', 'warning', 'detail', 'reason'}
        for path in SOURCES:
            route = path.name == 'app.py' or path.stem.endswith('_routes')
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                values = []
                if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args:
                    if ast.unparse(node.exc.func) not in DIAGNOSTIC_EXCEPTIONS:
                        values.append(node.exc.args[0])
                elif route and isinstance(node, ast.keyword) and node.arg in fields:
                    values.append(node.value)
                elif route and isinstance(node, ast.Dict):
                    values.extend(value for key, value in zip(node.keys, node.values)
                                  if isinstance(key, ast.Constant) and key.value in fields)
                for value in values:
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        if value.value and value.value not in CATALOGUE:
                            missing.append((path.name, node.lineno, value.value))
        self.assertEqual(missing, [], 'Translate every literal server error in static/locales.json.')


if __name__ == '__main__':
    unittest.main()
