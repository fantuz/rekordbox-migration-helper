"""Read only the bundled project Markdown; no user-supplied document paths."""
import html
from itertools import islice
from pathlib import Path
import posixpath
import re
from urllib.parse import quote,unquote,urlsplit

ROOT=Path(__file__).resolve().parent
FILES={'overview':'README.md','changelog':'CHANGELOG.md','security':'SECURITY.md','contributing':'CONTRIBUTING.md','license':'LICENSE','third-party-notices':'THIRD-PARTY-NOTICES.txt',
       **{p.stem.lower():'docs/'+p.name for p in (ROOT/'docs').glob('*.md') if not p.name.startswith('.')}}

QUICK_START = (
    'overview', 'interface', 'inputs-and-restore', 'native-collection-views',
    'track-playback', 'cloud-file-health', 'usb-export-integrity', 'health-check',
)
MAINTAINER = frozenset({
    'apple-signing', 'contributing', 'delivery-report-2026-11-16', 'development-practices', 'pr-52-recovery', 'releasing',
    'repository-safeguards', 'repository-security', 'screenshots', 'security-findings',
    'validation-matrix',
})


def document_index(root=ROOT):
    """Keep stable chapter IDs but use the titles chosen by the document authors."""
    pinned = {key: number for number, key in enumerate(QUICK_START)}
    chapters = []
    for key, name in FILES.items():
        fallback = {'license': 'MIT License', 'third-party-notices': 'Third-party notices'}.get(
            key, key.replace('-', ' ').capitalize()
        )
        title = fallback
        try:
            with (Path(root)/name).open(encoding='utf-8') as source:
                if name.endswith('.md'):
                    for line in islice(source, 32):
                        match = re.fullmatch(r'#[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*\n?', line)
                        if match:
                            title = match[1]
                            break
        except FileNotFoundError:
            continue
        chapters.append({'id': key, 'file': name, 'title': title,
                         'section': 'maintainer' if key in MAINTAINER else 'guide'})
    return sorted(chapters, key=lambda row: (row['section'] == 'maintainer',
                                            pinned.get(row['id'], len(pinned)),
                                            row['title'].casefold(), row['id']))


def render_document(name,root=ROOT):
    from markdown_it import MarkdownIt
    if name not in FILES:raise ValueError('Unknown documentation chapter')
    source=FILES[name];text=(Path(root)/source).read_text(encoding='utf-8')
    text=re.sub(r'<!-- project-(badges|downloads):start -->.*?<!-- project-\1:end -->','',text,flags=re.S)
    parser=MarkdownIt('js-default').enable('table')
    tokens=parser.parse(text)
    def links(items):
        for token in items:
            if token.type=='link_open':
                href=token.attrGet('href') or ''
                try:parts=urlsplit(href)
                except ValueError:parts=None
                if parts and parts.scheme in ('https','http') and parts.netloc:
                    token.attrSet('target','_blank');token.attrSet('rel','noopener noreferrer')
                elif parts and not parts.scheme and not parts.netloc and not href.startswith(('/','\\')):
                    relative=posixpath.normpath(posixpath.join(posixpath.dirname(source),unquote(parts.path)))
                    match=next((key for key,value in FILES.items() if value==relative),None)
                    if match:token.attrSet('href','#documentation/'+match);token.attrSet('data-help-doc',match)
                    elif not parts.path:token.attrSet('href','#')
                    elif relative.startswith('docs/') and relative.endswith('.json'):
                        token.attrSet('href','https://github.com/fantuz/rekordbox-migration-helper/blob/main/'+quote(relative));token.attrSet('target','_blank');token.attrSet('rel','noopener noreferrer')
                    else:token.attrSet('href','#');token.attrSet('aria-disabled','true')
                else:token.attrSet('href','#');token.attrSet('aria-disabled','true')
            if token.children:links(token.children)
    links(tokens)
    # The view's own title is the page's only h1, so chapter headings start at h2 (#249).
    for token in tokens:
        if token.type in ('heading_open','heading_close') and token.tag in ('h1','h2','h3','h4','h5'):
            token.tag='h'+str(int(token.tag[1])+1)
    # README badges and external images must not cause automatic network requests.
    parser.renderer.rules['image']=lambda tokens,idx,options,env:'<span class="documentation-image">'+html.escape(tokens[idx].content)+'</span>'
    return {'id':name,'file':source,'language':'en','html':parser.renderer.render(tokens,parser.options,{})}


def register(app):
    from flask import jsonify,send_file
    @app.get('/api/docs')
    def documentation_chapters():
        return jsonify(language='en', chapters=document_index())
    @app.get('/api/docs/<name>')
    def document_page(name):return jsonify(render_document(name))
    @app.get('/api/docs/<name>/source')
    def document_source(name):
        if name not in FILES:raise ValueError('Unknown documentation chapter')
        return send_file(ROOT/FILES[name],mimetype='text/markdown; charset=utf-8',as_attachment=True,download_name=Path(FILES[name]).name)
