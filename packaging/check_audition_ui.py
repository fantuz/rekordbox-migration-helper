"""Exercise the persistent audition dock with synthetic PCM through the real media routes."""

from array import array
from copy import deepcopy
from math import pi, sin
import re
from sys import byteorder
import wave

from ui_navigation import select_collection
from metadata_export import track


def write_tone(path, duration, frequency, sample_rate=16000):
    period = [sin(2 * pi * frequency * index / sample_rate) for index in range(sample_rate)]
    quiet = array('h', (int(1500 * sample) for sample in period))
    loud = array('h', (int(12500 * sample) for sample in period))
    if byteorder != 'little':
        quiet.byteswap()
        loud.byteswap()
    with wave.open(str(path), 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(quiet.tobytes() * (duration // 2) + loud.tobytes() * (duration - duration // 2))


# A hot cue name of 40 characters outside the Basic Multilingual Plane, as the server caps it.
ASTRAL_NAME = '\U0001f3a7' * 39 + '\u2026'

CUE_GEOMETRY = """() => {
  const wave=document.querySelector('#audition-waveform').getBoundingClientRect();
  const seek=document.querySelector('#audition-seek').getBoundingClientRect();
  const layer=document.querySelector('#audition-cues').getBoundingClientRect();
  const audio=document.querySelector('#audition-audio');
  const center=box=>(box.left+box.right)/2;
  return {wave:{left:wave.left,right:wave.right,top:wave.top,bottom:wave.bottom,width:wave.width},
    seek:{left:seek.left,right:seek.right},layer:{left:layer.left,right:layer.right},
    duration:audio.duration,
    cues:[...document.querySelectorAll('#audition-cues .audition-cue')].map(node=>{
      const box=node.getBoundingClientRect(),flag=node.querySelector('.audition-cue-flag');
      const shape=node.querySelector('svg');
      const stroke=document.querySelector('#audition-cues .audition-cue-line[data-index="'+node.dataset.index+'"]');
      const line=stroke&&getComputedStyle(stroke);
      return {kind:node.dataset.kind,center:center(box),top:box.top,bottom:box.bottom,
        width:box.width,height:box.height,name:node.getAttribute('aria-label'),title:node.title,
        tag:node.tagName,tabindex:node.tabIndex,direction:getComputedStyle(node).direction,
        flag:flag&&{text:flag.textContent,colour:getComputedStyle(flag).backgroundColor,
          ink:getComputedStyle(flag).color,halo:getComputedStyle(flag).boxShadow,
          center:center(flag.getBoundingClientRect())},
        line:line&&{height:parseFloat(line.height),colour:line.backgroundColor,halo:line.boxShadow,
          center:center(stroke.getBoundingClientRect())},
        shape:shape&&{center:center(shape.getBoundingClientRect()),
          bottom:shape.getBoundingClientRect().bottom,
          fill:getComputedStyle(shape.querySelector('path')).fill,
          stroke:getComputedStyle(shape.querySelector('path')).stroke}};
    }),
    loops:[...document.querySelectorAll('#audition-cues .audition-loop')].map(node=>{
      const box=node.getBoundingClientRect();
      return {left:box.left,right:box.right,top:box.top,bottom:box.bottom};
    })};
}"""


def theme(page, value):
    page.evaluate(
        """value => {const select=document.querySelector('#theme');select.value=value;
        select.dispatchEvent(new Event('change',{bubbles:true}));}""",
        value,
    )


def language(page, value, seek_to=None):
    held = []
    if seek_to is not None:
        # Hold the view's reload, which comes after the page has saved its form values.
        page.route('**/api/insights/tracks?*', lambda route: held.append(route))
    page.evaluate(
        """value => {const select=document.querySelector('#language');select.value=value;
        select.dispatchEvent(new Event('change',{bubbles:true}));}""",
        value,
    )
    audio = page.locator('#audition-audio')
    if seek_to is not None:
        page.wait_for_function('document.documentElement.dataset.languageBusy==="true"')
        for _ in range(500):
            if held:
                break
            page.wait_for_timeout(20)
        assert held, 'the language change did not reload the track table'
        before = audio.evaluate('player => player.currentTime')
        assert abs(before - seek_to) > 1, before
        page.evaluate(SEEK_TO, seek_to)
        page.unroute('**/api/insights/tracks?*')
        for route in held:
            route.continue_()
    # The page then reloads its views and, when that is done, puts back the field values and focus it
    # had when the language changed, including the seek bar's. Wait for that, so it does not undo a
    # later step: in a slower browser it can finish after a cue key or click.
    page.wait_for_function(
        'value => document.documentElement.lang===value && document.documentElement.dataset.languageBusy!=="true"',
        arg=value,
    )
    if seek_to is not None:
        # A seek during a language change keeps its place: the handle follows the audio.
        assert abs(audio.evaluate('player => player.currentTime') - seek_to) < 0.01
        handle = page.locator('#audition-seek').evaluate('slider => Number(slider.value)')
        assert abs(handle - seek_to) < 0.01, ('seek handle restored after a language change', handle, seek_to)
        page.evaluate(SEEK_TO, before)


def fit_dock(page, width):
    page.set_viewport_size({'width': width, 'height': 900})
    page.wait_for_function("""() => {
      const dock=document.querySelector('#audition-dock'),bounds=dock.getBoundingClientRect();
      return Math.abs(bounds.bottom-innerHeight)<1 && bounds.left>=0 &&
        bounds.right<=innerWidth+.5 && dock.scrollWidth<=dock.clientWidth+1 &&
        document.documentElement.scrollWidth<=innerWidth+1;
    }""")


def wait_seconds(page, value):
    page.wait_for_function(
        'value => Math.abs(document.querySelector("#audition-audio").currentTime-value)<.05', arg=value
    )


# Pixels of the seek handle: those that differ both from the handle at the start and near the end of
# the track. The filled part of the track differs from only one of them, and the rest from neither.
# The centre is weighted by how much each pixel differs, so anti-aliased edges count in part.
HANDLE_PIXELS = """async images => {
  const [shown,first,last]=await Promise.all(images.map(async data=>{
    const bytes=Uint8Array.from(atob(data),character=>character.charCodeAt(0));
    const bitmap=await createImageBitmap(new Blob([bytes],{type:'image/png'}));
    const canvas=document.createElement('canvas');
    canvas.width=bitmap.width;canvas.height=bitmap.height;
    const context=canvas.getContext('2d');
    context.drawImage(bitmap,0,0);
    return context.getImageData(0,0,bitmap.width,bitmap.height);
  }));
  const {width,height}=shown;
  const distance=(other,at)=>Math.abs(shown.data[at]-other.data[at])+
    Math.abs(shown.data[at+1]-other.data[at+1])+Math.abs(shown.data[at+2]-other.data[at+2]);
  let top=Infinity,bottom=-Infinity,weight=0,moment=0;
  for(let y=0;y<height;y++)for(let x=0;x<width;x++){
    const at=4*(y*width+x),differs=Math.min(distance(first,at),distance(last,at));
    if(differs<=12)continue;
    if(differs>48){top=Math.min(top,y);bottom=Math.max(bottom,y+1);}
    weight+=differs;moment+=differs*(x+.5);
  }
  return {imageWidth:width,center:weight?moment/weight:null,top,bottom};
}"""


SEEK_TO = """async value => {
  const audio=document.querySelector('#audition-audio'),seek=document.querySelector('#audition-seek');
  if(audio.currentTime!==value){
    const seeked=new Promise(resolve=>audio.addEventListener('seeked',resolve,{once:true}));
    audio.currentTime=value;
    await seeked;
  }
  await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  return Number(seek.value);
}"""


def seek_handles(page, seconds):
    """Measure where the browser draws the seek handle at each time, in viewport pixels.

    The handle belongs to the range input, so it is found in screenshots, not in the DOM. The player
    moves it as it does during playback: by setting the audio position.
    """
    from base64 import b64encode
    from math import ceil, floor

    seek = page.locator('#audition-seek')
    audio = page.locator('#audition-audio')
    box = seek.evaluate("""slider => {const box=slider.getBoundingClientRect();
        return {left:box.left,right:box.right,top:box.top,bottom:box.bottom};}""")
    resume, duration = audio.evaluate('player => [player.currentTime, player.duration]')

    def shot(value):
        assert abs(page.evaluate(SEEK_TO, value) - value) < 0.01, ('seek handle not moved', value)
        data = seek.screenshot(animations='disabled', caret='hide')
        assert abs(seek.evaluate('slider => Number(slider.value)') - value) < 0.01, ('seek handle moved', value)
        return b64encode(data).decode()

    # Just before the end, so the player does not finish the track.
    ends = [shot(0), shot(duration - 0.05)]
    handles = []
    try:
        for at in seconds:
            found = page.evaluate(HANDLE_PIXELS, [shot(at), *ends])
            # Element screenshots cover the smallest whole-pixel rectangle around the element.
            left, top = floor(box['left'] + 1e-3), floor(box['top'] + 1e-3)
            assert found['imageWidth'] == ceil(box['right'] - 1e-3) - left, (found, box)
            assert found['center'] is not None and found['bottom'] > found['top'], ('no seek handle', at, found, box)
            handles.append(
                {
                    'center': left + found['center'],
                    'height': found['bottom'] - found['top'],
                    'top': top + found['top'],
                    'bottom': top + found['bottom'],
                }
            )
    finally:
        page.evaluate(SEEK_TO, resume)
    return handles


def check_cue_markers(page, dock, output, expect):
    """Cues drawn on the waveform: flags, triangles, loop span, seeking, RTL, themes and widths."""
    audio = page.locator('#audition-audio')
    seconds = (3, 5, 9, 10.5)
    measured = []

    def aligned(label):
        geometry = page.evaluate(CUE_GEOMETRY)
        wave = geometry['wave']
        assert wave['width'] > 100 and abs(wave['bottom'] - wave['top'] - 48) <= 1, (label, wave)
        # Waveform and cues are inset by half a seek thumb, so a cue lines up with the thumb at its time.
        for box in (wave, geometry['layer']):
            assert abs(box['left'] - geometry['seek']['left'] - 8) <= 1, (label, box, geometry['seek'])
            assert abs(geometry['seek']['right'] - box['right'] - 8) <= 1, (label, box, geometry['seek'])
        for cue, at in zip(geometry['cues'], seconds):
            expected = wave['left'] + wave['width'] * at / geometry['duration']
            anchor = cue['flag']['center'] if cue['flag'] else cue['shape']['center']
            assert abs(anchor - expected) <= 1.5, (label, cue, expected)
            if cue['kind'] == 'hot':
                assert abs(cue['line']['center'] - expected) <= 1.5, (label, cue, expected)
            assert wave['top'] - 1 <= cue['top'] and cue['bottom'] <= wave['bottom'] + 1, (label, cue, wave)
        # The cue at each time lines up with the seek handle the browser draws at that time. The waveform
        # is inset by half the handle: the handle is round, so its height is its width. (Its middle rows
        # cannot be told from a filled track of the same colour, so its width is not measured.)
        handles = seek_handles(page, seconds)
        offsets = []
        for cue, at, handle in zip(geometry['cues'], seconds, handles):
            anchor = cue['flag']['center'] if cue['flag'] else cue['shape']['center']
            inset = wave['left'] - geometry['seek']['left']
            assert abs(handle['height'] - 2 * inset) <= 1, ('seek handle size', label, handle, inset)
            assert abs(anchor - handle['center']) <= 1.5, ('cue away from the seek handle', label, cue, at, handle)
            offsets.append(round(anchor - handle['center'], 2))
        measured.append(
            {'label': label, 'handle': sorted({handle['height'] for handle in handles}), 'cue_offsets': offsets}
        )
        [loop] = geometry['loops']
        for edge, at in (('left', 5), ('right', 7)):
            expected = wave['left'] + wave['width'] * at / geometry['duration']
            assert abs(loop[edge] - expected) <= 1.5, (label, loop, expected)
        assert abs(loop['top'] - wave['top']) <= 1 and abs(loop['bottom'] - wave['bottom']) <= 1, (label, loop)
        return geometry

    geometry = aligned('english')
    memory, loop_start, hot_a, hot_b = geometry['cues']
    assert [cue['kind'] for cue in geometry['cues']] == ['memory', 'memory', 'hot', 'hot']
    assert all(cue['tag'] == 'BUTTON' for cue in geometry['cues'])
    assert [cue['tabindex'] for cue in geometry['cues']] == [0, -1, -1, -1]
    assert memory['name'] == 'Memory cue at 0:03: Invented intro' == memory['title']
    assert loop_start['name'] == 'Memory cue at 0:05, loop to 0:07: Invented loop'
    assert hot_a['name'] == 'Hot cue A at 0:09: <b>Drop</b>'
    # The server's 40-character name is kept whole, without splitting an emoji into a lone surrogate.
    assert hot_b['name'] == 'Hot cue B at 0:10: ' + ASTRAL_NAME == hot_b['title'], ascii(hot_b['name'])
    assert {cue['direction'] for cue in geometry['cues']} == {'ltr'}
    # Hot cues: a full-height line in the cue colour with a lettered flag on top.
    assert hot_a['flag']['text'] == 'A' and hot_b['flag']['text'] == 'B'
    assert hot_a['flag']['colour'] == 'rgb(29, 78, 216)' and hot_b['flag']['colour'] == 'rgb(255, 230, 0)'
    assert hot_a['flag']['ink'] == 'rgb(255, 255, 255)' and hot_b['flag']['ink'] == 'rgb(0, 0, 0)'
    assert hot_a['line']['colour'] == 'rgb(29, 78, 216)' and abs(hot_a['line']['height'] - 48) <= 1
    for cue in (hot_a, hot_b):
        assert cue['flag']['halo'] != 'none' and cue['line']['halo'] != 'none', cue
        assert abs(cue['top'] - geometry['wave']['top']) <= 1
    # Memory cues: an outlined triangle on the bottom edge, with no flag or letter.
    for cue in (memory, loop_start):
        assert cue['flag'] is None and cue['shape'] and cue['shape']['stroke'] not in ('none', ''), cue
        assert abs(cue['shape']['bottom'] - geometry['wave']['bottom']) <= 1.5, cue
    expect(dock.locator('#audition-cues .audition-cue-flag').nth(0)).to_have_text('A')

    # In forced colours, cues and their focus ring take the system colours, whatever their own colour.
    page.emulate_media(forced_colors='active')
    forced = page.evaluate('() => matchMedia("(forced-colors: active)").matches')
    if forced:
        dock.locator('#audition-cues .audition-cue').nth(2).focus()
        page.keyboard.press('ArrowRight')
        page.keyboard.press('ArrowLeft')
        system = page.evaluate("""() => {
          const probe=document.createElement('span');
          probe.style.cssText='color:CanvasText;background:Canvas;outline:1px solid Highlight';
          document.body.append(probe);
          const style=getComputedStyle(probe),colours=[style.color,style.backgroundColor,style.outlineColor];
          probe.remove();
          return colours;
        }""")
        geometry = page.evaluate(CUE_GEOMETRY)
        for cue in geometry['cues']:
            if cue['flag']:
                assert (cue['flag']['colour'], cue['flag']['ink'], cue['line']['colour']) == (*system[:2], system[0]), (
                    cue,
                    system,
                )
            else:
                assert sorted((cue['shape']['fill'], cue['shape']['stroke'])) == sorted(system[:2]), (cue, system)
        focus_ring = (
            dock.locator('#audition-cues .audition-cue').nth(2).evaluate('node => getComputedStyle(node).outlineColor')
        )
        assert focus_ring == system[2], (focus_ring, system)
        # The seek handle keeps its size and place in system colours.
        [handle] = seek_handles(page, (9,))
        inset = geometry['wave']['left'] - geometry['seek']['left']
        assert abs(handle['height'] - 2 * inset) <= 1, ('forced colours', handle, inset)
        assert abs(geometry['cues'][2]['flag']['center'] - handle['center']) <= 1.5, ('forced colours', handle)
        dock.screenshot(path=str(output / 'audition-cues-forced-colours.png'))
    page.emulate_media(forced_colors='none')

    # Clicking a flag seeks to its cue; [ and ] move between cues while focus is in the dock.
    def at_time(value):
        page.wait_for_function(
            'value => Math.abs(document.querySelector("#audition-audio").currentTime-value)<.05', arg=value
        )

    assert audio.evaluate('player => player.paused')
    dock.locator('#audition-cues .audition-cue[data-kind=hot]').nth(1).click()
    at_time(10.5)
    expect(dock.locator('#audition-cues .audition-cue').nth(3)).to_be_focused()
    page.keyboard.press('[')
    at_time(9)
    expect(dock.locator('#audition-cues .audition-cue').nth(2)).to_be_focused()
    page.keyboard.press('[')
    at_time(5)
    page.keyboard.press(']')
    at_time(9)
    page.keyboard.press('ArrowLeft')
    expect(dock.locator('#audition-cues .audition-cue').nth(1)).to_be_focused()
    assert audio.evaluate('player => Math.abs(player.currentTime-9)<.05')
    dock.locator('#audition-seek').focus()
    page.keyboard.press(']')
    at_time(10.5)
    expect(dock.locator('#audition-seek')).to_be_focused()
    page.keyboard.press(']')
    at_time(10.5)
    # Keys typed outside the dock keep their meaning.
    page.locator('.nav[data-view="insights"]').focus()
    page.keyboard.press('[')
    at_time(10.5)
    dock.locator('#audition-cues .audition-cue').nth(0).click()
    at_time(3)
    assert audio.evaluate('player => player.paused')

    # Light and dark themes, Arabic right to left, and the narrow layout.
    screenshots = []
    for code in ('en', 'ar'):
        language(page, code, seek_to=6 if code == 'ar' else None)
        for selected in ('light', 'dark'):
            theme(page, selected)
            for width in (1440, 390):
                fit_dock(page, width)
                aligned(f'{code} {selected} {width}')
                name = f'audition-cues-{code}-{selected}-{width}.png'
                dock.screenshot(path=str(output / name))
                screenshots.append(name)
                if (code, selected, width) == ('en', 'dark', 390):
                    page.screenshot(path=str(output / 'audition-dock-narrow.png'))
    rtl = page.evaluate(CUE_GEOMETRY)['cues']
    assert page.evaluate('document.documentElement.dir') == 'rtl'
    assert rtl[2]['name'] == 'نقطة Hot Cue A عند 0:09: «<b>Drop</b>»', rtl[2]['name']
    assert rtl[0]['center'] < rtl[3]['center']
    # Tooltips and names read right to left, while positions keep the left-to-right time scale.
    assert {cue['direction'] for cue in rtl} == {'rtl'}
    language(page, 'en')
    theme(page, 'dark')
    page.set_viewport_size({'width': 1440, 'height': 1050})
    return {
        'markers': 4,
        'loop_spans': 1,
        'flags': ['A', 'B'],
        'click_seek': True,
        'bracket_keys': True,
        'roving_focus': True,
        'rtl_alignment': True,
        'handle_alignment': measured,
        'themes': ['light', 'dark'],
        'forced_colours': forced,
        'screenshots': screenshots,
    }


# A 10-minute track with cues half a second apart: two hot cues with a memory cue between them,
# two memory cues, and two hot cues at the end of the track, where the flags cannot move further to
# the right. The memory cue at 120.25 seconds stays at its time while the hot cue flags above it
# move to either side, so a moved flag's target must not reach into the memory cue's target.
CLOSE_CUES = [
    {'seconds': 120, 'kind': 'hot', 'letter': 'A', 'color': '#e11d48', 'name': 'Invented build'},
    {'seconds': 120.25, 'kind': 'memory', 'name': 'Invented riser'},
    {'seconds': 120.5, 'kind': 'hot', 'letter': 'B'},
    {'seconds': 420, 'kind': 'memory', 'name': 'Invented break'},
    {'seconds': 420.5, 'kind': 'memory'},
    {'seconds': 599, 'kind': 'hot', 'letter': 'C'},
    {'seconds': 599.5, 'kind': 'hot', 'letter': 'D', 'color': '#ffe600'},
]

# The most cues the server sends: 32 hot cues within four seconds and 32 memory cues within three.
DENSE_CUES = [
    {'seconds': 100 + index / 8, 'kind': 'hot', **({'letter': chr(65 + index)} if index < 16 else {})}
    for index in range(32)
] + [{'seconds': 450 + index / 10, 'kind': 'memory'} for index in range(32)]

# Where each cue can be clicked. `full` is true when the whole 24 by 24 pixel target around the flag
# or triangle belongs to that cue; `strip` counts the 22 points across the target, level with the flag
# or triangle, where a click reaches that cue. Points stay 1.5 pixels inside each edge: Chromium finds
# the element under a point to within about a pixel, so two targets that meet are told apart only
# away from their shared edge.
CUE_TARGETS = """() => {
  const owner=(x,y)=>document.elementFromPoint(x,y)?.closest?.('.audition-cue');
  const center=box=>(box.left+box.right)/2;
  // What a click reaches instead, so a failure names the element in the way.
  const named=node=>node?node.localName+(node.id?'#'+node.id:'')+[...node.classList].map(name=>'.'+name).join('')
    +(node.dataset?.index?'['+node.dataset.index+']':''):'nothing';
  return [...document.querySelectorAll('#audition-cues .audition-cue')].map(node=>{
    const box=node.getBoundingClientRect(),hot=node.dataset.kind==='hot';
    const mark=(node.querySelector('.audition-cue-flag')||node.querySelector('svg')).getBoundingClientRect();
    const middle=center(mark),top=hot?box.top:box.bottom-24,level=hot?(mark.top+mark.bottom)/2:mark.bottom-3;
    const corners=[[middle,top+12],[middle-10.5,top+1.5],[middle+10.5,top+1.5],[middle-10.5,top+22.5],
      [middle+10.5,top+22.5]];
    let strip=0;
    const misses=[];
    for(const [x,y,inStrip] of [...corners,...Array.from({length:22},(_,step)=>[middle-10.5+step,level,true])]){
      if(owner(x,y)===node)strip+=Boolean(inStrip);
      else misses.push([+x.toFixed(2),+y.toFixed(2),named(document.elementFromPoint(x,y))]);
    }
    const stroke=document.querySelector('#audition-cues .audition-cue-line[data-index="'+node.dataset.index+'"]');
    const lead=document.querySelector('#audition-cues .audition-cue-lead[data-index="'+node.dataset.index+'"]');
    const leadBox=lead?.getBoundingClientRect(),tick=lead&&getComputedStyle(lead,'::before');
    return {index:Number(node.dataset.index),kind:node.dataset.kind,text:node.textContent,
      shift:parseFloat(node.style.getPropertyValue('--cue-shift'))||0,shifted:node.hasAttribute('data-shifted'),
      mark:{left:mark.left,right:mark.right,top:mark.top,bottom:mark.bottom,center:middle,level},
      full:corners.every(([x,y])=>owner(x,y)===node),strip,misses,
      line:stroke&&{center:center(stroke.getBoundingClientRect()),colour:getComputedStyle(stroke).backgroundColor},
      lead:leadBox?.width?{left:leadBox.left,right:leadBox.right,top:leadBox.top,bottom:leadBox.bottom,
        colour:getComputedStyle(lead).backgroundColor}:null,
      tick:!hot&&leadBox?.width&&tick.content!=='none'&&tick.content!=='normal'?{
        center:leadBox.left+parseFloat(tick.left)+parseFloat(tick.width)/2,colour:tick.backgroundColor}:null};
  });
}"""


def check_close_cues(page, dock, output, expect):
    """Cues half a second apart in a 10-minute track each keep a flag or triangle of their own."""
    audio = page.locator('#audition-audio')
    markers = dock.locator('#audition-cues .audition-cue')
    expect(markers).to_have_count(len(CLOSE_CUES))

    def spread(label):
        geometry = page.evaluate(CUE_GEOMETRY)
        targets = page.evaluate(CUE_TARGETS)
        viewport = page.evaluate('innerWidth')
        wave, layer = geometry['wave'], geometry['layer']
        assert [target['index'] for target in targets] == list(range(len(CLOSE_CUES))), (label, targets)
        for target, cue in zip(targets, CLOSE_CUES):
            expected = wave['left'] + wave['width'] * cue['seconds'] / geometry['duration']
            # The whole 24-pixel target is this cue's own: no other flag covers any part of it.
            assert target['full'] and target['strip'] == 22, (label, target)
            # It also stays 12 pixels inside the window: Firefox draws the page scrollbar over the page
            # there, and a click on it moves the page instead. Hot cue D, at the end of the track, is the test.
            center = target['mark']['center']
            assert center - 12 >= 11.5 and center + 12 <= viewport - 11.5, (label, target, viewport)
            # The flag or triangle stays on the waveform and moves no further than it needs to.
            assert layer['left'] - 8 <= target['mark']['left'] and target['mark']['right'] <= layer['right'] + 8
            assert abs(target['mark']['center'] - expected) <= 24.5, (label, target, expected)
            assert abs(target['mark']['center'] - expected - target['shift']) <= 1, (label, target, expected)
            # The page counts a cue as moved from half a pixel, as audition.js does; a smaller shift
            # is drawn without a joining bar.
            moved = abs(target['shift']) >= 0.5
            assert target['shifted'] == moved, (label, target)
            # The cue's time is still marked where it is: a hot cue line, or a tick under a moved triangle.
            marked = target['line'] if cue['kind'] == 'hot' else target['tick'] if moved else target['mark']
            assert marked and abs(marked['center'] - expected) <= 1.5, (label, target, expected)
            # A short line joins a moved flag or triangle to that mark.
            lead = target['lead']
            assert bool(lead) == moved, (label, target, expected)
            if lead:
                ends = sorted((expected, target['mark']['center']))
                assert abs(lead['left'] - ends[0]) <= 1.5 and abs(lead['right'] - ends[1]) <= 1.5, (label, lead, ends)
                assert wave['top'] - 1 <= lead['top'] and lead['bottom'] <= wave['bottom'] + 1, (label, lead)
        # Lines and joining bars are drawn under every flag and triangle.
        assert page.evaluate("""() => {
          const nodes=[...document.querySelector('#audition-cues').children];
          return nodes.slice(nodes.findIndex(node=>node.matches('.audition-cue'))).every(node=>node.matches('.audition-cue'));
        }"""), label
        for row in ('hot', 'memory'):
            marks = [target['mark'] for target in targets if target['kind'] == row]
            # Flags and triangles keep their time order and do not overlap.
            assert all(left['right'] <= right['left'] for left, right in zip(marks, marks[1:])), (label, marks)
        return targets

    def click_each(label, targets):
        for target, cue in zip(targets, CLOSE_CUES):
            page.mouse.click(target['mark']['center'], target['mark']['level'])
            wait_seconds(page, cue['seconds'])
            expect(markers.nth(target['index'])).to_be_focused()
        page.mouse.move(0, 0)
        assert audio.evaluate('player => player.paused'), label

    screenshots = []
    for code in ('en', 'ar'):
        language(page, code)
        for selected in ('light', 'dark'):
            theme(page, selected)
            for width in (1440, 390):
                fit_dock(page, width)
                label = f'{code} {selected} {width}'
                targets = spread(label)
                if selected == 'dark':
                    click_each(label, targets)
                name = f'audition-close-cues-{code}-{selected}-{width}.png'
                dock.screenshot(path=str(output / name))
                screenshots.append(name)
    assert page.evaluate('document.documentElement.dir') == 'rtl'
    rtl = page.evaluate(CUE_TARGETS)
    hot = [target for target in rtl if target['kind'] == 'hot']
    assert [target['text'] for target in hot] == ['A', 'B', 'C', 'D']
    assert hot[0]['mark']['center'] < hot[1]['mark']['center'] < hot[2]['mark']['center']
    language(page, 'en')

    # The keys still reach every cue in time order.
    markers.nth(0).focus()
    page.keyboard.press('Enter')
    wait_seconds(page, 120)
    page.keyboard.press(']')
    wait_seconds(page, 120.25)
    expect(markers.nth(1)).to_be_focused()
    page.keyboard.press('End')
    expect(markers.nth(len(CLOSE_CUES) - 1)).to_be_focused()
    page.keyboard.press('Enter')
    wait_seconds(page, 599.5)

    # Forced colours: the joining lines and ticks take the system text colour too.
    page.emulate_media(forced_colors='active')
    forced = page.evaluate('() => matchMedia("(forced-colors: active)").matches')
    if forced:
        text = page.evaluate("""() => {
          const probe=document.createElement('span');
          probe.style.cssText='color:CanvasText';
          document.body.append(probe);
          const colour=getComputedStyle(probe).color;
          probe.remove();
          return colour;
        }""")
        targets = page.evaluate(CUE_TARGETS)
        # Every hot cue line, and every moved triangle's tick and joining bar, is drawn.
        assert all(target['line'] for target in targets if target['kind'] == 'hot'), targets
        assert all(
            target['lead'] and (target['kind'] == 'hot' or target['tick']) for target in targets if target['shifted']
        ), targets
        for target in targets:
            colours = {target[part]['colour'] for part in ('line', 'tick', 'lead') if target[part]}
            assert colours <= {text}, (target, text)
    page.emulate_media(forced_colors='none')
    page.set_viewport_size({'width': 1440, 'height': 1050})
    return {'close_cues': len(CLOSE_CUES), 'each_clickable': True, 'forced_colours': forced, 'screenshots': screenshots}


def check_dense_cues(page, dock, output, expect):
    """With 64 cues bunched together, every one keeps a place to click, in time order on the waveform."""
    markers = dock.locator('#audition-cues .audition-cue')
    expect(markers).to_have_count(len(DENSE_CUES))
    page.mouse.move(0, 0)
    screenshots = []
    for code in ('en', 'ar'):
        language(page, code)
        for width in (390, 1440):
            fit_dock(page, width)
            name = f'audition-dense-cues-{code}-{width}.png'
            dock.screenshot(path=str(output / name))
            screenshots.append(name)
            geometry = page.evaluate(CUE_GEOMETRY)
            targets = page.evaluate(CUE_TARGETS)
            layer = geometry['layer']
            for row in ('hot', 'memory'):
                marks = [target['mark'] for target in targets if target['kind'] == row]
                assert len(marks) == 32
                assert all(left['center'] < right['center'] for left, right in zip(marks, marks[1:])), (code, width)
                assert layer['left'] - 8 <= marks[0]['left'] and marks[-1]['right'] <= layer['right'] + 8
            narrow = [target for target in targets if target['strip'] < 4]
            assert not narrow, (code, width, narrow)
            for target, cue in zip(targets, DENSE_CUES):
                if cue['kind'] == 'hot':
                    expected = (
                        geometry['wave']['left'] + geometry['wave']['width'] * cue['seconds'] / geometry['duration']
                    )
                    assert abs(target['line']['center'] - expected) <= 1.5, (code, width, target)
    language(page, 'en')
    markers.nth(0).focus()
    page.keyboard.press('End')
    expect(markers.nth(len(DENSE_CUES) - 1)).to_be_focused()
    page.keyboard.press('Enter')
    wait_seconds(page, DENSE_CUES[-1]['seconds'])
    page.set_viewport_size({'width': 1440, 'height': 1050})
    return {'dense_cues': len(DENSE_CUES), 'each_has_a_target': True, 'screenshots': screenshots}


def check_audition_ui(browser, base, store, root, output, original_sid):
    from playwright.sync_api import expect

    folder = root / 'audition-synthetic'
    folder.mkdir()
    first = folder / 'Synthetic quiet & loud 日本語.wav'
    second = folder / 'Synthetic second note.wav'
    long = folder / 'Synthetic ten minutes.wav'
    write_tone(first, 12, 220)
    write_tone(second, 9, 330)
    write_tone(long, 600, 440, sample_rate=8000)
    original_audio = {path: path.read_bytes() for path in (first, second, long)}
    titles = {
        'first': 'Synthetic quiet & loud 日本語',
        'second': 'Synthetic second note',
        'long': 'Synthetic ten minutes',
    }
    artist = 'Invented audition artist'
    tracks = [
        track(
            {
                'id': identity,
                'title': titles[identity],
                'artist': artist,
                'current_path': str(path),
                'genre': 'Synthetic',
                'duration': duration,
                'bpm': 120,
                'play_count': 1,
            }
        )
        for identity, path, duration in (('first', first, 12), ('second', second, 9), ('long', long, 600))
    ]
    # Cue details as a rekordbox XML capture stores them: a memory cue, a memory
    # loop, and hot cues A and B in a dark and a light colour.
    cue_details = [
        {'seconds': 3, 'kind': 'memory', 'name': 'Invented intro'},
        {'seconds': 5, 'kind': 'memory', 'end': 7, 'name': 'Invented loop'},
        {'seconds': 9, 'kind': 'hot', 'letter': 'A', 'color': '#1d4ed8', 'name': '<b>Drop</b>'},
        {'seconds': 10.5, 'kind': 'hot', 'letter': 'B', 'color': '#ffe600', 'name': ASTRAL_NAME},
    ]
    tracks[0]['playback_cues'] = cue_details
    tracks[2]['playback_cues'] = CLOSE_CUES
    expected_cues = {'first': cue_details, 'second': [], 'long': CLOSE_CUES}
    snapshot = {
        'schema': 1,
        'scope_key': 'synthetic:audition',
        'source_kind': 'Synthetic audition',
        'tracks': tracks,
        'playlists': [],
        'capabilities': {},
    }
    sid = store.save_snapshot(snapshot, 'Audition synthetic collection')['id']
    original_snapshot = deepcopy(store.snapshot(sid))

    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1050})
    context.add_init_script("""localStorage.setItem('library-workbench.language.v1','en');
        window.auditionMediaErrors=[];
        document.addEventListener('error', event=>{
          const player=event.target;
          if(player.id==='audition-audio')window.auditionMediaErrors.push({
            time:player.currentTime, error:player.error ? [player.error.code,player.error.message] : null
          });
        },true);
        // Where pointer events land, for a failure report.
        window.auditionPointerEvents=[];
        for(const type of ['pointerdown','mousedown','pointerup','mouseup','click']){
          window.addEventListener(type, event=>{
            const node=event.target;
            window.auditionPointerEvents.push([type, node.id || node.getAttribute?.('class') || node.localName,
              Math.round(event.clientX), Math.round(event.clientY)]);
            window.auditionPointerEvents.splice(0, window.auditionPointerEvents.length-12);
          },true);
        }
    """)
    page = context.new_page()
    dock = page.locator('#audition-dock')
    audio = page.locator('#audition-audio')
    toggle = dock.locator('#audition-toggle')
    errors, requests, launches, media_responses = [], [], [], []
    phase = 'load collection'
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append(request.url))
    grant_url = base + '/api/playback/preview'
    stream_pattern = re.compile(re.escape(grant_url) + r'/[a-f0-9]{48}$')
    status = dock.locator('#audition-status')

    def record_media(response):
        if response.url.startswith(grant_url):
            media_responses.append(
                (
                    response.request.method,
                    response.status,
                    response.request.headers.get('range'),
                    response.headers.get('content-range'),
                )
            )

    page.on('response', record_media)

    def play_button(identity):
        button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
        # Navigation can replace the first row while playback availability
        # is still being checked. Bring whichever row is current into view
        # until its visible-track probe has finished.
        page.wait_for_function(
            """id => {
            const table=document.querySelector('#dj-tracks:not(.insight-loading)');
            const node=table && Array.from(table.querySelectorAll('[data-play-track]'))
                .find(row => row.dataset.playTrack===id);
            if(!node || !node.getClientRects().length)return false;
            const bounds=node.getBoundingClientRect();
            if(node.disabled || bounds.top<0 || bounds.bottom>innerHeight-100)
                node.scrollIntoView({block:'center'});
            return !node.disabled;
        }""",
            arg=identity,
            timeout=12000,
        )
        expect(button).to_be_enabled()
        expect(button).to_have_attribute('aria-label', 'Audition track')
        return button

    def open_audition(identity):
        button = play_button(identity)
        # macOS WebKit can focus the list on a pointer click. Exercise focus
        # retention with keyboard activation, keeping the pointer paths below.
        button.focus()
        expect(button).to_be_focused()
        with page.expect_response(
            lambda response: response.url == grant_url and response.request.method == 'POST'
        ) as grant:
            button.press('Enter')
        response = grant.value
        assert response.ok, response.status
        assert response.request.post_data_json == {'snapshot': sid, 'track_id': identity}
        preview = response.json()
        assert preview['title'] == titles[identity] and preview['artist'] == artist
        assert preview['cues'] == expected_cues[identity], preview['cues']
        expect(dock).to_be_visible()
        expect(dock.locator('#audition-title')).to_have_text(titles[identity])
        expect(dock.locator('#audition-artist')).to_have_text(artist)
        expect(page.locator('#track-detail-dialog')).to_be_hidden()
        expect(button).to_be_focused()
        return grant_url + '/' + preview['id']

    def wait_audition(stream):
        page.wait_for_function(
            """src => {
            const player=document.querySelector('#audition-audio');
            return player.currentSrc===src && player.readyState>=2 && !player.paused && player.currentTime>0;
        }""",
            arg=stream,
        )

    def start_audition(identity):
        stream = open_audition(identity)
        wait_audition(stream)
        return stream

    def set_fraction(locator, fraction):
        locator.evaluate(
            """(slider, fraction) => {
          const lowest=Number(slider.min),highest=Number(slider.max);
          slider.value=String(lowest+(highest-lowest)*fraction);
          slider.dispatchEvent(new Event('input',{bubbles:true}));
          slider.dispatchEvent(new Event('change',{bubbles:true}));
        }""",
            fraction,
        )

    def external(route):
        launches.append(route.request.post_data_json)
        route.fulfill(json={'opened': True})

    page.route('**/api/playback/open', external)
    try:
        page.goto(base, wait_until='networkidle')
        page.evaluate('() => Journeys.load()')
        page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', sid)
        page.locator('.nav[data-view="insights"]').click()
        page.wait_for_selector('#dj-snapshot option[value="' + sid + '"]', state='attached')
        select_collection(page, '#dj-snapshot', sid)
        page.select_option('#dj-perspective', 'all')
        page.locator('#dj-filter-form button[type="submit"]').click()
        page.wait_for_selector('#dj-tracks [data-insight-open="first"]')
        expect(dock).to_be_hidden()

        phase = 'start and pause first track'
        first_reads = []

        def hold_first_audio(route):
            if route.request.method == 'GET' and not first_reads:
                first_reads.append(route)
            else:
                route.continue_()

        page.route(stream_pattern, hold_first_audio)
        with page.expect_response(
            lambda response: response.url.startswith(grant_url + '/') and response.url.endswith('/waveform')
        ) as waveform:
            with page.expect_request(lambda request: stream_pattern.fullmatch(request.url) and request.method == 'GET'):
                first_stream = open_audition('first')
            expect(status).to_have_text('Loading audio…')
            expect(dock.locator('#audition-seek')).to_be_disabled()
            dock_height = dock.bounding_box()['height']
            assert first_reads and first_stream + '/waveform' not in requests
            first_reads[0].continue_()
            page.unroute(stream_pattern)
            wait_audition(first_stream)
        expect(status).to_have_text('')
        expect(toggle).to_have_accessible_name('Pause')
        expect(toggle).to_be_enabled()
        expect(toggle).to_have_attribute('data-transport', 'pause')
        expect(toggle.locator('[data-icon="pause"]')).to_be_visible()
        markers = dock.locator('#audition-cues .audition-cue')
        expect(markers).to_have_count(4)
        expect(dock.locator('#audition-cues')).to_have_accessible_name('Cue points')
        expect(dock.locator('#audition-cue-summary')).to_have_text(
            'Cue points at 0:03, 0:05, 0:09 (hot cue A), 0:10 (hot cue B). '
            'Press [ or ] to jump to the previous or next cue.'
        )
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        expect(toggle).to_have_accessible_name('Play')
        expect(toggle).to_have_attribute('data-transport', 'play')
        expect(toggle.locator('[data-icon="play"]')).to_be_visible()

        phase = 'read range and waveform'
        wav = original_audio[first]
        part = context.request.get(first_stream, headers={'Range': 'bytes=44-95'})
        assert part.status == 206
        assert part.headers['content-range'] == f'bytes 44-95/{len(wav)}'
        assert part.body() == wav[44:96]
        peaks_response = waveform.value
        assert peaks_response.url == first_stream + '/waveform' and peaks_response.ok
        peaks = peaks_response.json()['peaks']
        assert len(peaks) >= 8 and all(0 <= level <= 1 for level in peaks)
        assert max(peaks[-len(peaks) // 4 :]) > 2 * max(peaks[: len(peaks) // 4]) > 0
        expect(dock.locator('#audition-waveform')).to_be_visible()
        assert abs(dock.bounding_box()['height'] - dock_height) <= 1

        phase = 'draw cues on the waveform'
        cue_report = check_cue_markers(page, dock, output, expect)

        phase = 'verify bottom alignment and narrow layout'
        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 900})
            page.wait_for_function("""() => {
              const dock=document.querySelector('#audition-dock');
              const bounds=dock.getBoundingClientRect();
              return Math.abs(bounds.bottom-innerHeight)<1 && bounds.left>=0 &&
                bounds.right<=innerWidth+.5 && dock.scrollWidth<=dock.clientWidth+1;
            }""")
        page.set_viewport_size({'width': 1440, 'height': 1050})

        phase = 'seek while paused and resume'
        set_fraction(dock.locator('#audition-seek'), 0.50)
        page.wait_for_function("""() => {const player=document.querySelector('#audition-audio');
            return player.paused && !player.seeking && Math.abs(player.currentTime-player.duration/2)<.4;}""")
        set_fraction(dock.locator('#audition-volume'), 0.35)
        page.wait_for_function('Math.abs(document.querySelector("#audition-audio").volume-0.35)<0.05')
        toggle.click()
        page.wait_for_function('!document.querySelector("#audition-audio").paused')
        expect(toggle).to_have_accessible_name('Pause')

        phase = 'navigate while playing and pause'
        start_view = page.locator('.nav[data-view="start"]')
        start_view.click()
        expect(page.locator('#view-start')).to_be_visible()
        expect(dock).to_be_visible()
        assert audio.evaluate('(player,source) => player.currentSrc===source && !player.paused', first_stream)
        phase = 'open the playing track metadata with another collection selected'
        page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', original_sid)
        assert page.evaluate('() => Journeys.context().snapshot') == original_sid
        title = dock.get_by_role('button', name='Metadata editor: ' + titles['first'])
        audio.evaluate("""player => {
            window.fixtureTitleAudio = player;
            window.fixtureTitleAudioEvents = [];
            for (const type of ['pause', 'play', 'seeking', 'emptied']) {
              player.addEventListener(type, () => window.fixtureTitleAudioEvents.push(type));
            }
        }""")
        with page.expect_response(base + '/api/lab/track?snapshot=' + sid + '&track_id=first') as metadata:
            title.press('Enter')
        assert metadata.value.ok
        details = page.locator('#track-detail-dialog')
        expect(details.locator('#track-detail-title')).to_have_text(titles['first'])
        assert audio.evaluate("""(player,source) => player===window.fixtureTitleAudio &&
            player.currentSrc===source && !player.paused &&
            window.fixtureTitleAudioEvents.length===0""", first_stream)
        details.get_by_role('button', name='Close track details', exact=True).click()
        expect(details).to_be_hidden()
        expect(title).to_be_focused()
        start_view.focus()
        expect(start_view).to_be_focused()
        # Pause while outside the track view and verify the next view change
        # does not displace focus or replace the playback source.
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', sid)
        insights = page.locator('.nav[data-view="insights"]')
        with page.expect_response(lambda response: response.url.startswith(base + '/api/insights/tracks?')):
            insights.click()
        expect(page.locator('#view-insights')).to_be_visible()
        page.locator('#dj-tracks:not(.insight-loading)').wait_for(state='visible')
        expect(dock).to_be_visible()
        assert audio.evaluate('(player,source) => player.currentSrc===source && player.paused', first_stream)

        phase = 'replace the track and wait for natural end'
        with page.expect_response(lambda response: response.url == first_stream + '/close') as first_close:
            second_stream = start_audition('second')
        assert first_close.value.status == 204
        assert context.request.get(first_stream, headers={'Range': 'bytes=0-1'}).status == 404
        assert second_stream != first_stream and dock.locator('audio').count() == 1
        expect(markers).to_have_count(0)
        expect(dock.locator('#audition-cues')).to_be_hidden()
        expect(dock.locator('#audition-cue-summary')).to_have_text('')
        # A track without cues keeps the earlier 23-pixel waveform row, with or without a waveform.
        expect(dock.locator('#audition-waveform')).to_be_visible()
        rows = dock.locator('.audition-scrubber').evaluate('node => getComputedStyle(node).gridTemplateRows')
        assert rows == '23px 20px', rows
        assert abs(dock.locator('#audition-waveform').bounding_box()['height'] - 23) <= 1
        # Keep focus on the page while waiting for a real media ended event.
        play_button('second').focus()
        audio.evaluate("""player => {
          window.fixtureAuditionEnded=false;
          player.addEventListener('ended', () => {window.fixtureAuditionEnded=true;}, {once:true});
        }""")
        with page.expect_response(lambda response: response.url == second_stream + '/close') as ended_close:
            audio.evaluate('player => {player.currentTime=player.duration-.25;}')
            page.wait_for_function('window.fixtureAuditionEnded===true')
        expect(dock).to_be_hidden()
        assert ended_close.value.status == 204
        expect(play_button('second')).to_be_focused()
        assert audio.get_attribute('src') in (None, '') and audio.evaluate('player => player.paused')

        phase = 'close the dock'
        reopened = start_audition('first')
        close = dock.locator('#audition-close')
        close.focus()
        expect(close).to_be_focused()
        with page.expect_response(lambda response: response.url == reopened + '/close') as closed:
            close.press('Enter')
        expect(dock).to_be_hidden()
        assert closed.value.status == 204
        expect(play_button('first')).to_be_focused()
        assert not launches

        phase = 'diagnose a refused media stream and retry explicitly'
        refused_reads = []

        def refuse_media(route):
            refused_reads.append(route.request.method)
            route.fulfill(status=404, body='')

        page.route(stream_pattern, refuse_media)
        refused = open_audition('first')
        expect(status).to_have_text('This preview expired or the audio file changed. Retry the preview.')
        expect(toggle).to_have_accessible_name('Retry audio preview')
        expect(toggle).to_be_enabled()
        assert refused_reads.count('HEAD') == 1 and 'GET' in refused_reads
        assert not launches
        page.unroute(stream_pattern)
        with page.expect_response(
            lambda response: response.url == grant_url and response.request.method == 'POST'
        ) as retry:
            toggle.click()
        assert retry.value.ok
        retried = grant_url + '/' + retry.value.json()['id']
        assert retried != refused
        wait_audition(retried)
        expect(status).to_have_text('')
        close.click()
        expect(dock).to_be_hidden()

        phase = 'spread cues half a second apart'
        start_audition('long')
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        close_report = check_close_cues(page, dock, output, expect)
        close.click()
        expect(dock).to_be_hidden()

        phase = 'draw 64 cues bunched together'

        def dense_cues(route):
            response = route.fetch()
            route.fulfill(response=response, json={**response.json(), 'cues': DENSE_CUES})

        page.route(grant_url, dense_cues)
        expected_cues['long'] = DENSE_CUES
        start_audition('long')
        page.unroute(grant_url)
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        dense_report = check_dense_cues(page, dock, output, expect)
        close.click()
        expect(dock).to_be_hidden()

        # A refused preview remains usable through the explicit external
        # action, with no automatic operating-system launch.
        phase = 'verify external fallback'
        held = []
        page.route('**/api/playback/preview', lambda route: held.append(route))
        with page.expect_request(lambda request: request.url == grant_url and request.method == 'POST'):
            play_button('first').click()
        expect(status).to_have_text('Loading audio…')
        assert not launches and len(held) == 1
        held[0].fulfill(status=400, json={'error': 'This track is no longer available for local preview'})
        page.unroute('**/api/playback/preview')
        expect(status).to_have_text('This track is no longer available for local preview')
        fallback = dock.locator('#audition-external')
        expect(fallback).to_have_accessible_name('Open in default media player')
        expect(fallback).to_be_enabled()
        assert not launches
        fallback.click()
        page.wait_for_function('document.querySelector("#toast").textContent.includes("default media player")')
        assert launches == [{'snapshot': sid, 'track_id': 'first'}]

        assert all(url.startswith(base) or url.startswith('blob:') for url in requests)
        assert not errors, errors
        assert store.snapshot(sid) == original_snapshot and store.overrides(snapshot['scope_key']) == {}
        assert all(path.read_bytes() == before for path, before in original_audio.items())
        return {
            'real_wav': True,
            'byte_range': True,
            'measured_waveform': True,
            'navigation_and_focus': True,
            'pause_seek_volume': True,
            'single_preview': True,
            'ended_and_close': True,
            'explicit_external_fallback': True,
            'responsive_bottom_dock': True,
            'loading_before_waveform': True,
            'stable_dock_height': True,
            'cue_markers': cue_report,
            'close_cues': close_report,
            'dense_cues': dense_report,
            'transport_icons': True,
            'title_opens_playing_track_metadata_without_restarting': True,
            'explicit_stream_retry': True,
            'targeted_grant_error': True,
        }
    except Exception as error:
        page.screenshot(path=str(output / 'audition-dock-failure.png'))
        state = audio.evaluate("""player => ({
            paused: player.paused, time: player.currentTime, duration: player.duration,
            ready: player.readyState, mediaError: player.error ? [player.error.code, player.error.message] : null,
            status: document.querySelector('#audition-status').textContent,
            observedMediaErrors: window.auditionMediaErrors
        })""")
        layout = page.evaluate("""() => {
          const close=document.querySelector('#audition-close').getBoundingClientRect();
          const x=(close.left+close.right)/2,y=(close.top+close.bottom)/2,hit=document.elementFromPoint(x,y);
          const named=node=>node&&(node.id||node.getAttribute('class')||node.localName);
          return {viewport:[innerWidth,innerHeight],close:[x,y],atClose:named(hit),focused:named(document.activeElement),
            seek:document.querySelector('#audition-seek').value,pointer:window.auditionPointerEvents};
        }""")
        raise AssertionError(
            f'Audition phase {phase}; media state {state}; layout {layout}; page errors {errors}; '
            f'responses {media_responses[-12:]}'
        ) from error
    finally:
        try:
            if not page.is_closed():
                page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', original_sid)
        finally:
            context.close()
