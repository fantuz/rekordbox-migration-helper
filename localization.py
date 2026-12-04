"""Interface catalogues only. Library metadata and machine-readable keys stay raw."""
from hashlib import sha256
import json
from pathlib import Path
import re

LANGUAGES={'en':'English','de':'Deutsch','fr':'Français','it':'Italiano','es':'Español',
           'el':'Ελληνικά','pl':'Polski','cs':'Čeština','ru':'Русский',
           'ja':'日本語','ar':'العربية','pt-PT':'Português (Portugal)','pt-BR':'Português (Brasil)'}
PLACEHOLDERS=re.compile(r'\{([a-zA-Z][a-zA-Z0-9_]*)\}')


def catalogues(assets):
    messages=json.loads((Path(assets)/'locales.json').read_text(encoding='utf-8'))['messages']
    return {code:{key:values.get(code,key) for key,values in messages.items()} for code in LANGUAGES}


def script_data(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False).replace('&','\\u0026').replace('<','\\u003c').replace('>','\\u003e').replace('\u2028','\\u2028').replace('\u2029','\\u2029')


def browser_catalogues(assets):
    return 'window.WORKBENCH_LOCALES='+script_data({'languages':LANGUAGES,'messages':catalogues(assets)})+';'


def register(app, assets):
    from flask import Response,request
    built=[]

    def script():
        """Return the catalogue script and its validator, rebuilt only when locales.json changes."""
        state=(Path(assets)/'locales.json').stat();stamp=(state.st_mtime_ns,state.st_size)
        entry=built[0] if built else None
        if entry is None or entry[0]!=stamp:
            body=browser_catalogues(assets).encode('utf-8')
            entry=(stamp,body,sha256(body).hexdigest()[:32]);built[:]=[entry]
        return entry[1],entry[2]

    @app.get('/api/i18n.js')
    def interface_catalogues():
        # The browser still asks on every load, but an unchanged catalogue answers 304 with no body.
        body,validator=script()
        response=Response(body,mimetype='text/javascript',headers={'Cache-Control':'no-cache','X-Content-Type-Options':'nosniff'})
        response.set_etag(validator)
        return response.make_conditional(request)
