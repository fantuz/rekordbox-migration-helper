from test_support import workspace_client
from collections import Counter
from contextlib import ExitStack
from html.parser import HTMLParser
import ast
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask

import app as application
import documentation
import localization
from localization import LANGUAGES,PLACEHOLDERS,browser_catalogues,catalogues

ROOT=Path(__file__).parent
ASSETS=ROOT/'static'


class Markers(HTMLParser):
    def __init__(self):
        super().__init__();self.keys=set();self.unmarked=[];self.language_options=[];self.language_depth=0
    def handle_starttag(self,tag,attrs):
        attributes=dict(attrs)
        self.keys.update(value for key,value in attrs if key in ('data-i18n','data-i18n-placeholder','data-i18n-title','data-i18n-aria'))
        for name,marker in [('placeholder','data-i18n-placeholder'),('title','data-i18n-title'),('aria-label','data-i18n-aria')]:
            value=attributes.get(name,'')
            # The file-URI example is a literal path, not interface prose.
            if any(c.isalpha() for c in value) and not value.startswith('file://') and marker not in attributes:
                self.unmarked.append((tag,attributes.get('id'),name,value))
        if tag=='select' and (attributes.get('id')=='language' or 'data-language-select' in attributes):self.language_depth+=1
        if tag=='option' and self.language_depth:self.language_options.append([attributes.get('value'),''])
    def handle_data(self,data):
        if self.language_depth and self.language_options:self.language_options[-1][1]+=data
    def handle_endtag(self,tag):
        if tag=='select' and self.language_depth:self.language_depth-=1


# Inventory quoted literal keys without treating comments or HTML/string contents
# as JavaScript calls. Dynamic data/enum lookups remain outside this static check;
# the real-browser suite verifies their rendered behavior.
JS_TOKENS=re.compile(r'''/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|[A-Za-z_$][\w$]*|[^\s]''',re.S)
JS_REGEXP=re.compile(r'/((?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\[\\\r\n])*)/[a-z]*')
def javascript_tokens(source):
    tokens=[];offset=0
    while offset<len(source):
        match=JS_TOKENS.match(source,offset)
        if not match:offset+=1;continue
        token=match.group();offset=match.end()
        if token.startswith(('/*','//')):continue
        # Quotes inside a RegExp character class are not string delimiters.
        if token=='/' and (not tokens or tokens[-1] in ('=','(', '[','{',',',':','!','?',';','&','|','+','-','*','%','~','^','>','<','return','throw','case','yield','await')):
            regex=JS_REGEXP.match(source,match.start())
            if regex:tokens.append('<regexp>');offset=regex.end();continue
        tokens.append(token)
    return tokens

# A file-local alias such as `const t=key=>I18n.t(key)` or `label=key=>esc(t(key))` passes its first
# argument straight to the catalogue, so its literal arguments are message keys too (#196).
ALIAS_PATTERN=r'([A-Za-z_$][\w$]*)\s*=\s*\(?\s*([A-Za-z_$][\w$]*)\s*(?:,[^()=]*)?\)?\s*=>\s*(?:esc\s*\(\s*)?(?:{callees})\s*\(\s*\2\s*[,)]'
def translation_aliases(source):
    # Also cover direct assignments such as `const translate = I18n.t`.
    found=set(re.findall(r'\b([A-Za-z_$][\w$]*)\s*=\s*I18n\s*\.\s*t\s*(?=[,;]|$)',source,re.M))
    while True:
        callees='|'.join(['I18n\\s*\\.\\s*t',*map(re.escape,sorted(found))])
        new={name for name,_ in re.findall(ALIAS_PATTERN.format(callees=callees),source)}-found
        if not new:return found
        found|=new

def literal_message_keys(source):
    """Yield the quoted message keys passed to I18n.t, I18n.html, I18n.text or a file-local alias.

    Besides a lone literal, this reads each branch of a `?:` and each operand of `||` or `??`, so
    `I18n.t(ok?'Ready':'Failed')` yields both keys. A literal that is compared, concatenated or used as
    a condition is not a key.
    """
    tokens=javascript_tokens(source);aliases=translation_aliases(source)
    openers={'(':')','[':']','{':'}'}
    for i in range(len(tokens)-1):
        direct=tokens[i]=='I18n' and tokens[i+1:i+2]==['.'] and i+3<len(tokens) and tokens[i+2] in ('t','html','text') and tokens[i+3]=='('
        alias=tokens[i] in aliases and tokens[i+1]=='(' and (i==0 or tokens[i-1] not in ('.','function'))
        if not (direct or alias):continue
        argument=i+4 if direct else i+2
        if direct and tokens[i+2]=='text':
            depth=0
            while argument<len(tokens):
                token=tokens[argument]
                if token==',' and depth==0:argument+=1;break
                if token in openers:depth+=1
                elif token in (')',']','}'):
                    if depth==0:break
                    depth-=1
                argument+=1
        # Walk the first argument. Literals count only at its top level or inside grouping parentheses.
        stack=[];k=argument
        while k<len(tokens):
            token=tokens[k]
            if token in openers:
                stack.append(token=='(' and (k==argument or tokens[k-1] in ('(','?',':','|','&','!',',')));k+=1;continue
            if token in (')',']','}'):
                if not stack:break
                stack.pop();k+=1;continue
            if token==',' and not stack:break
            if token.startswith(('"',"'")) and all(stack):
                before=tokens[k-1] if k>argument else '('
                after=tokens[k+1] if k+1<len(tokens) else ')'
                condition=after=='?' and tokens[k+2:k+3]!=['?']
                if before in ('(','?',':','|') and after in (')',',',':','|','?') and not condition:
                    # Project message keys use ordinary quoted strings; Python also
                    # decodes their \u/\x escapes and escaped line continuations.
                    yield ast.literal_eval(token).replace('\\/','/')
            k+=1


class LocalizationTests(unittest.TestCase):
    def test_catalogue_has_no_duplicate_keys_or_unknown_language_codes(self):
        duplicates=[]
        def unique(pairs):
            result={}
            for key,value in pairs:
                if key in result:duplicates.append(key)
                result[key]=value
            return result
        raw=json.loads((ASSETS/'locales.json').read_text(encoding='utf-8'),object_pairs_hook=unique)
        self.assertEqual(duplicates,[],duplicates)
        self.assertEqual(raw['schema'],1)
        for key,values in raw['messages'].items():self.assertFalse(set(values)-set(LANGUAGES),(key,set(values)-set(LANGUAGES)))

    def test_every_supported_language_has_complete_safe_messages_and_matching_slots(self):
        raw=json.loads((ASSETS/'locales.json').read_text(encoding='utf-8'))['messages']
        self.assertEqual(set(LANGUAGES),{'en','de','fr','it','es','el','pl','cs','ru','ja','ar','pt-PT','pt-BR'})
        self.assertGreater(len(raw),100)
        for key,values in raw.items():
            self.assertNotIn('@@',key)
            english=values.get('en',key)
            original=Counter(PLACEHOLDERS.findall(english['other'] if isinstance(english,dict) else english))
            for language in LANGUAGES:
                if language!='en':self.assertIn(language,values,(key,language))
                localized=values.get(language,key)
                if isinstance(localized,dict):
                    self.assertIn('other',localized,(key,language))
                    self.assertIn('count',original,(key,language))
                    self.assertFalse(set(localized)-{'zero','one','two','few','many','other'},(key,language))
                    messages=localized.values()
                else:
                    messages=(localized,)
                for text in messages:
                    self.assertIsInstance(text,str,(key,language));self.assertTrue(text.strip(),(key,language))
                    self.assertEqual(Counter(PLACEHOLDERS.findall(text)),original,(key,language))
                    self.assertNotRegex(text,r'<(?:script|img|iframe|style)\b')

    def test_source_markers_have_catalogues_without_translating_machine_keys(self):
        available=catalogues(ASSETS)['en']
        for name in ('index.html','explorer.html'):
            parser=Markers();parser.feed((ASSETS/name).read_text(encoding='utf-8'))
            self.assertFalse(parser.keys-set(available),(name,parser.keys-set(available)))
        self.assertNotIn('use strict',available)
        self.assertNotIn('(prefers-color-scheme: light)',available)
        self.assertNotIn('POST',available)
        self.assertNotIn('source_track',available)
        script=browser_catalogues(ASSETS)
        self.assertNotIn('</script>',script.lower());self.assertNotIn('\u2028',script)
        client=workspace_client(application);response=client.get('/api/i18n.js')
        self.assertEqual(response.status_code,200);self.assertIn('text/javascript',response.content_type)

    def test_catalogue_script_is_built_once_and_revalidated(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'locales.json'
            source.write_text(json.dumps({'messages':{'Loading':{'de':'Laden'}}}),encoding='utf-8')
            app=Flask(__name__);localization.register(app,folder);client=app.test_client()
            with patch.object(localization,'browser_catalogues',wraps=localization.browser_catalogues) as builder:
                first=client.get('/api/i18n.js');again=client.get('/api/i18n.js')
                validator=first.headers['ETag']
                unchanged=client.get('/api/i18n.js',headers={'If-None-Match':validator})
                self.assertEqual(builder.call_count,1)
                self.assertEqual((first.status_code,again.status_code,unchanged.status_code),(200,200,304))
                self.assertEqual(unchanged.data,b'');self.assertEqual(again.headers['ETag'],validator)
                self.assertEqual(first.headers['Cache-Control'],'no-cache')
                self.assertIn('Laden',first.get_data(as_text=True));self.assertIn('text/javascript',first.content_type)
                # An edited catalogue is served at once, even to a browser holding the old validator.
                source.write_text(json.dumps({'messages':{'Loading':{'de':'Wird geladen'}}}),encoding='utf-8')
                state=source.stat();os.utime(source,ns=(state.st_atime_ns,state.st_mtime_ns+1_000_000_000))
                edited=client.get('/api/i18n.js',headers={'If-None-Match':validator})
                self.assertEqual((edited.status_code,builder.call_count),(200,2))
                self.assertIn('Wird geladen',edited.get_data(as_text=True));self.assertNotEqual(edited.headers['ETag'],validator)

    def test_interface_attributes_and_native_language_selectors_are_prepared(self):
        for name in ('index.html','explorer.html'):
            parser=Markers();parser.feed((ASSETS/name).read_text(encoding='utf-8'))
            self.assertEqual(parser.unmarked,[],(name,parser.unmarked))
            self.assertEqual([(code,label.strip()) for code,label in parser.language_options],list(LANGUAGES.items()),name)

    def test_literal_key_inventory_reads_branches_operands_and_aliases(self):
        source=("const t=key=>I18n.t(key),text=key=>esc(t(key)),label=(key,params)=>I18n.t(key,params);"
                "const mapped=value=>t(names[value]||value);const translate=I18n.t;"
                "translate(a?'Direct alias':(b||'Alias fallback'));"
                "I18n.t(ok?'Ready':'Failed');I18n.t(state==='a'?'Shown A':\"Shown B\");I18n.t(note||'Fallback');"
                "I18n.t(value??'Nullish');I18n.html('Rich {slot0}');I18n.text(node,'Plain');"
                "t('Alias');text('Escaped alias');label('Alias with {count}',{count:2});mapped('not a key');"
                "I18n.t('Prefix '+value);I18n.t(choose('inner'));I18n.t({a:'object'}[x]);obj.t('method');")
        self.assertEqual(sorted(literal_message_keys(source)),
                         sorted(['Ready','Failed','Shown A','Shown B','Fallback','Nullish','Rich {slot0}','Plain',
                                 'Alias','Escaped alias','Alias with {count}','Direct alias','Alias fallback']))

    def test_history_only_localizes_generated_title_placeholders(self):
        from history_browser import history_session
        title = 'Track metadata unavailable'
        sample = {'capabilities': {'history_details': True}, 'tracks': [{'id': 'known', 'title': title}],
                  'histories': [{'id': 'set', 'entries': [{'track_id': 'known'}, {'track_id': 'missing'},
                                                         {'track_id': 'archived', 'title': title}]}]}
        rows = history_session(sample, 'set')['rows']
        self.assertEqual([row['title'] for row in rows], [title] * 3)
        self.assertEqual([row.get('title_is_placeholder', False) for row in rows], [False, True, False])
        self.assertIn(rows[1]['title'], catalogues(ASSETS)['en'])

    def test_literal_javascript_messages_exist_in_the_shared_catalogue(self):
        available=set(catalogues(ASSETS)['en'])
        for path in sorted(ASSETS.glob('*.js')):
            if path.name.endswith('.min.js'):continue
            keys=set(literal_message_keys(path.read_text(encoding='utf-8')))
            self.assertFalse(keys-available,(path.name,sorted(keys-available)))

    def test_new_pages_have_translations_in_every_supported_language(self):
        messages=json.loads((ASSETS/'locales.json').read_text(encoding='utf-8'))['messages']
        required=('queued','preview','complete_with_errors','interrupted','cancelled','service_paused',
                  'candidate_needs_review','needs_local_tags','no_match','service_error','not_requested',
                  'requests','cached','votes','done','candidate matches','rating available',
                  'genre available','year available','tags available','service errors',
                  'Results pages','Sort all results','Sort all results by','Details',
                  'Not playable','Playable?','Group by','Other','Bubble sizes reflect included metadata only.',
                  'Monitor source journal changes','Choose a saved source capture to monitor.',
                  'Keyboard shortcuts','Next candidate','Previous candidate','Candidate {position} of {total}',
                  'Use keyboard shortcuts in Duplicate review',
                  'The shortcuts act on the selected candidate. They are ignored while you type in a field or another dialog is open.',
                  'A decision key acts only on the comparison on screen. When the comparison is out of sight, the first press brings it into view. '
                  'While a candidate is loading or a decision is being saved, the key is ignored.')
        for key in required:
            self.assertIn(key,messages)
            self.assertEqual(set(messages[key]),set(LANGUAGES)-{'en'},key)
            self.assertTrue(all(messages[key][lang].strip() for lang in LANGUAGES if lang!='en'),key)
        for key,lang in [('queued','de'),('Not playable','fr'),('Group by','it')]:
            self.assertNotEqual(messages[key][lang],key)

    def test_usb_integrity_report_labels_are_localized(self):
        # Format, severity and count labels use runtime lookup, so the literal JS inventory cannot see them.
        messages=json.loads((ASSETS/'locales.json').read_text(encoding='utf-8'))['messages']
        keys=('Classic Device Library','OneLibrary only','Classic Device Library and OneLibrary',
              'No supported catalog detected','Error','Warning','Information','Tracks','Playlists',
              'Errors','Warnings','Omitted findings','Track ID','Playlist ID','Position',
              'Reading integrity report','Verifying trusted prolink executable')
        for key in keys:
            self.assertIn(key,messages)
            self.assertTrue(all(messages[key][lang].strip() for lang in LANGUAGES if lang!='en'),key)

    def test_dynamic_localization_paths_and_metadata_are_kept_separate(self):
        source=(ASSETS/'lab.js').read_text(encoding='utf-8')
        self.assertIn('I18n.t(r.status)',source)
        self.assertIn('I18n.t(t.status)',source)
        self.assertIn("I18n.t('requests')",source)
        self.assertIn("I18n.t('cached')",source)
        self.assertIn('I18n.t(Object.hasOwn(labSummaryLabels,k)',source)
        summary_map=source.split('const labSummaryLabels=Object.freeze({',1)[1].split('});',1)[0]
        for label in re.findall(r":'([^']+)'",summary_map):
            self.assertIn(label,catalogues(ASSETS)['en'])
        offline=(ASSETS/'explorer.js').read_text(encoding='utf-8')
        self.assertIn('initializeOfflineBubbles();snapshotNotes();render();',offline)
        self.assertIn("I18n.t('Other')",offline)
        journal=(ASSETS/'app.js').read_text(encoding='utf-8')
        self.assertIn('function setJournalStatus(',journal)

    def test_offline_template_replacement_tokens_occur_once(self):
        text=(ASSETS/'explorer.html').read_text(encoding='utf-8')
        for token in ('@@TITLE@@','@@VIEW@@','@@MODE@@','@@STYLES@@','@@DATA@@','@@APP@@'):self.assertEqual(text.count(token),1,token)

    def test_documentation_disables_html_and_network_images_and_keeps_local_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'docs').mkdir()
            (root/'docs'/'sample.md').write_text('# Sample\n\n<script>window.bad=1</script>\n\n![image](https://example.invalid/pixel)\n\n[Next](next.md) [bad](javascript:alert(1)) [file](/etc/passwd)\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n',encoding='utf-8')
            with patch.dict(documentation.FILES,{'sample':'docs/sample.md','next':'docs/next.md'},clear=True):result=documentation.render_document('sample',root)
            text=result['html'];self.assertNotIn('<script>',text);self.assertNotIn('<img',text);self.assertNotIn('href="javascript:',text);self.assertNotIn('href="/etc/',text)
            self.assertIn('data-help-doc="next"',text);self.assertIn('<table>',text)
            with self.assertRaises(ValueError):documentation.render_document('../outside',root)

    def test_bundled_documentation_and_downloads_are_readable(self):
        client=workspace_client(application);index=client.get('/api/docs').json
        self.assertEqual(index['language'],'en');self.assertTrue(index['chapters'])
        self.assertIn('interface',{r['id'] for r in index['chapters']})
        for chapter in index['chapters']:
            page=client.get('/api/docs/'+chapter['id']);self.assertEqual(page.status_code,200,chapter)
            self.assertIn('html',page.json)
        response=client.get('/api/docs/interface/source');self.assertEqual(response.status_code,200);response.close()
        self.assertEqual(client.get('/api/docs/not-a-chapter').status_code,400)

    def test_unicode_upload_names_are_display_metadata_not_paths(self):
        client=workspace_client(application);headers={'X-Workbench-Token':application.TOKEN}
        with tempfile.TemporaryDirectory() as tmp:
            from temporary_files import TemporaryWorkspace
            workspace=TemporaryWorkspace(Path(tmp))
            with patch.object(application,'TEMPORARY',workspace),ExitStack() as cleanup:
                cleanup.callback(workspace.best_effort_cleanup)
                response=client.post('/api/import',json={'zip':'Συλλογή Łódź 🎧.zip','xml':'Český Русский.xml'},headers=headers)
                self.assertEqual(response.status_code,200,response.json)
                info=json.loads((workspace.folder(response.json['session'])/'upload.json').read_text(encoding='utf-8'))
                self.assertEqual(info['zip'],'Συλλογή Łódź 🎧.zip');self.assertEqual(info['xml'],'Český Русский.xml')
                for bad in ('bad\0.zip','bad\ud800.zip'):
                    response=client.post('/api/import',json={'zip':bad,'xml':'ok.xml'},headers=headers);self.assertEqual(response.status_code,400)
                self.assertEqual(client.post('/api/import',json=[],headers=headers).status_code,400)


# Catalogue keys that no source file names literally (#197). Some are built at run time; the count must not grow.
UNREFERENCED_KEYS = 128


class EnglishStyleTests(unittest.TestCase):
    """#197: one style in English: 'rekordbox' except at the start of a sentence, and British 'colour'."""

    def test_english_keys_use_one_brand_casing_and_spelling(self):
        messages = json.loads((ASSETS / 'locales.json').read_text(encoding='utf-8'))['messages']
        brand = [key for key in messages if re.search(r'(?<![.!?:]) Rekordbox\b|→ Rekordbox', key)]
        colour = [key for key in messages if re.search(r'\b[Cc]olor\b', key)]
        self.assertEqual((brand, colour), ([], []))

    def test_unreferenced_catalogue_keys_do_not_grow(self):
        import html

        messages = json.loads((ASSETS / 'locales.json').read_text(encoding='utf-8'))['messages']
        root = ASSETS.parent
        sources = [*root.glob('*.py'), *ASSETS.glob('*.js'), ASSETS / 'index.html']
        files = {path: path.read_text(encoding='utf-8') for path in sources if not path.name.startswith('test_')}
        text = ''.join(files.values())
        # Python combines adjacent literals and decodes escapes before the app sees the key.
        literals = {node.value for path, source in files.items() if path.suffix == '.py'
                    for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        unused = [key for key in messages if key not in literals and key not in text and html.escape(key, quote=False) not in text
                  and key.replace('"', '\\"') not in text]
        self.assertLessEqual(len(unused), UNREFERENCED_KEYS, 'Remove catalogue keys that no code uses any more.')
