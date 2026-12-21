// DOM logic tests, NOT browser rendering or iPad drag-and-drop certification.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { JSDOM } = require('jsdom');
const root = path.join(__dirname, '..', 'app', 'web');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
const script = fs.readFileSync(path.join(root, 'app.js'), 'utf8');
const image = i => ({ id: String(i).padStart(32, '0'), url: '/image/' + String(i).padStart(32, '0'),
  width: 600, height: 400, mime: 'image/png', time: i });
const snapshot = (images = [], version = 1, session = 'session') => ({ images, version, session,
  network: { urls: [], message: '仅本机', address_detected: false }, error: '', skipped: 0, max_images: 0 });
const tick = () => new Promise(resolve => setImmediate(resolve));

async function harness(initial = snapshot(), options = {}) {
  const dom = new JSDOM(html, { url: 'http://gallery.test:8765', runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window, events = [], intervals = [];
  let data = initial, clock = 100000, calls = 0, failing = false;
  w.Date.now = () => clock;
  w.AbortController = AbortController;
  w.isSecureContext = false;
  w.fetch = async () => { calls++; if (failing) throw new Error('offline'); return { ok: true, json: async () => data }; };
  w.setInterval = fn => { intervals.push(fn); return intervals.length; };
  w.scrollTo = () => {};
  if (options.observe) w.IntersectionObserver = class {
    constructor(callback) { w.intersect = callback; }
    observe() {}
    unobserve() {}
  };
  class Source {
    constructor(url) { this.url = url; this.listeners = {}; this.closed = false; events.push(this); }
    addEventListener(name, callback) { this.listeners[name] = callback; }
    close() { this.closed = true; }
  }
  w.EventSource = options.noSSE ? undefined : Source;
  if (options.xhr) w.XMLHttpRequest = options.xhr;
  if (options.size) w.localStorage.setItem('snipgallery-width', String(options.size));
  w.eval(script); await tick(); await tick();
  return { w, dom, events, intervals, q: s => w.document.querySelector(s),
    emit: value => events.at(-1).listeners.gallery({ data: JSON.stringify(value) }),
    data: value => { data = value; }, advance: n => { clock += n; }, calls: () => calls,
    offline: value => { failing = value; }, close: () => dom.window.close() };
}

test('empty state and initial fetch', async () => {
  const h = await harness(); try {
    assert.equal(h.q('#count').textContent, '0'); assert.equal(h.q('#empty').hidden, false);
    assert.equal(h.events[0].url, '/events'); assert.equal(h.calls(), 1);
  } finally { h.close(); }
});
test('whole-folder mode renders over 200 images and labels the scope', async () => {
  const h = await harness(snapshot(Array.from({length:205}, (_,i) => image(205-i)))); try {
    assert.equal(h.q('#grid').children.length, 205);
    assert.equal(h.q('#count').textContent, '205');
    assert.match(h.q('#scope').textContent, /全部图片/);
    assert.equal(h.q('#grid').lastElementChild.dataset.id, image(1).id);
    assert.equal(h.w.document.querySelectorAll('.tile img[src]').length, 3);
    h.emit({...snapshot([image(3)], 2), max_images:1});
    assert.match(h.q('#scope').textContent, /最新 1/);
  } finally { h.close(); }
});
test('newest first, native images, no file labels', async () => {
  const h = await harness(snapshot([image(2), image(1)])); try {
    assert.equal(h.q('.tile').dataset.id, image(2).id);
    assert.equal(h.q('.tile img').draggable, true);
    assert.equal(h.q('#count').textContent, '2'); assert.equal(h.q('#empty').hidden, true);
    const menu = new h.w.Event('contextmenu', {cancelable:true});
    h.q('.tile img').dispatchEvent(menu); assert.equal(menu.defaultPrevented, false);
  } finally { h.close(); }
});
test('SSE adds image without recreating existing nodes', async () => {
  const h = await harness(snapshot([image(1)])); try {
    const original = h.q('.tile');
    h.emit(snapshot([image(2), image(1)], 2));
    assert.equal(h.q('#grid').children[1], original);
    assert.equal(h.q('#grid').children.length, 2);
  } finally { h.close(); }
});
test('deletion cancels an unfinished image load', async () => {
  const h = await harness(snapshot([image(1)])); try {
    const img = h.q('.tile img');
    h.emit(snapshot([], 2)); assert.equal(img.hasAttribute('src'), false);
    assert.equal(h.q('#grid').children.length, 0); assert.equal(h.q('#empty').hidden, false);
  } finally { h.close(); }
});
test('same version after folder replacement still refreshes', async () => {
  const h = await harness(snapshot([image(1)], 1, 'old')); try {
    h.emit(snapshot([image(2)], 1, 'new'));
    assert.equal(h.q('.tile').dataset.id, image(2).id);
  } finally { h.close(); }
});
test('the displayed image is the original and native drag needs no preview', async () => {
  const h = await harness(snapshot([image(1)])); try {
    const img = h.q('.tile img');
    img.dispatchEvent(new h.w.Event('load'));
    assert.equal(h.q('.loading'), null);
    assert.equal(img.getAttribute('src'), image(1).url);
    assert.equal(img.closest('a'), null);
    const drag = new h.w.Event('dragstart', { bubbles:true, cancelable:true });
    img.dispatchEvent(drag);
    assert.equal(drag.defaultPrevented, false);
    img.click();
    assert.equal(h.q('dialog'), null);
    assert.equal(h.q('.tile img'), img);
  } finally { h.close(); }
});
test('visible images use a three-request queue and retry automatically', async () => {
  const h = await harness(snapshot([1,2,3,4,5,6].map(image)), {observe:true}); try {
    const tiles = Array.from(h.w.document.querySelectorAll('.tile'));
    const img = i => tiles[i].querySelector('img');
    assert.equal(h.q('img[src]'), null);
    h.w.intersect(tiles.slice(0,5).map(target => ({target,isIntersecting:true})));
    assert.equal(h.w.document.querySelectorAll('img[src]').length, 3);
    img(0).dispatchEvent(new h.w.Event('error'));
    assert.equal(tiles[0].classList.contains('failed'), true);
    assert.equal(img(3).getAttribute('src'),image(4).url);
    h.w.intersect([{target:tiles[4],isIntersecting:false}]);
    img(1).dispatchEvent(new h.w.Event('load'));
    await new Promise(resolve => setTimeout(resolve, 820));
    assert.equal(img(0).getAttribute('src'),image(1).url);
    img(0).dispatchEvent(new h.w.Event('load'));
    assert.equal(tiles[0].classList.contains('failed'), false);
    assert.equal(img(4).hasAttribute('src'), false);
    assert.equal(img(5).hasAttribute('src'), false);
  } finally { h.close(); }
});
test('removing pending images frees load slots for a new folder', async () => {
  const h = await harness(snapshot([1,2,3,4].map(image))); try {
    const old = h.q('.tile img');
    h.emit(snapshot([image(5)], 1, 'another'));
    assert.equal(old.onload, null);
    assert.equal(h.q('.tile img').getAttribute('src'), image(5).url);
  } finally { h.close(); }
});
test('layout width loads, changes and persists', async () => {
  const h = await harness(snapshot(), {size:280}); try {
    assert.equal(h.q('#size').value, '280');
    h.q('#size').value = '440'; h.q('#size').dispatchEvent(new h.w.Event('input'));
    assert.equal(h.w.document.documentElement.style.getPropertyValue('--tile'), '440px');
    assert.equal(h.w.localStorage.getItem('snipgallery-width'), '440');
  } finally { h.close(); }
});
test('error messages use textContent and cannot insert HTML', async () => {
  const h = await harness(); try {
    h.emit({...snapshot([],2), error:'<img src=x onerror=alert(1)>', skipped:2});
    assert.equal(h.q('#warning').hidden, false); assert.equal(h.q('#warning img'), null);
    assert.match(h.q('#warning').textContent, /2/);
  } finally { h.close(); }
});
test('skipped files show specific reasons and local diagnostic command', async () => {
  const h = await harness(); try {
    h.emit({...snapshot([],2), skipped:2,
      skip_reasons:{'无法读取，请检查权限或文件占用':1,'图片格式或完整性校验未通过':1}});
    assert.match(h.q('#warning').textContent,/无法读取/);
    assert.match(h.q('#warning').textContent,/完整性校验/);
    assert.match(h.q('#warning').textContent,/图片诊断/);
    assert.equal(h.q('#warning').hidden,false);
  } finally { h.close(); }
});
test('online event refetches and replaces SSE connection', async () => {
  const h = await harness(); try {
    const old = h.events[0]; h.data(snapshot([image(3)],2));
    h.w.dispatchEvent(new h.w.Event('online')); await tick(); await tick();
    assert.equal(old.closed, true); assert.equal(h.events.length, 2);
    assert.equal(h.q('#count').textContent, '1');
  } finally { h.close(); }
});
test('stalled SSE uses fallback polling; offline errors recover', async () => {
  const h = await harness(); try {
    h.offline(true); h.advance(8000); h.intervals[0](); await tick();
    assert.match(h.q('#connection').textContent, /重试/);
    h.offline(false); h.data(snapshot([image(4)],2)); h.advance(8000);
    h.intervals[0](); await tick(); await tick();
    assert.equal(h.q('#count').textContent, '1');
    assert.equal(h.q('#connection').classList.contains('online'), true);
  } finally { h.close(); }
});
test('pagehide closes SSE and BFCache pageshow restores it', async () => {
  const h = await harness(); try {
    h.w.dispatchEvent(new h.w.Event('pagehide')); assert.equal(h.events[0].closed,true);
    const ev = new h.w.Event('pageshow'); Object.defineProperty(ev,'persisted',{value:true});
    h.w.dispatchEvent(ev); await tick(); assert.equal(h.events.length,2);
  } finally { h.close(); }
});
test('polling works when EventSource is unavailable', async () => {
  const h = await harness(snapshot(), {noSSE:true}); try {
    h.data(snapshot([image(5)],2)); h.advance(8000); h.intervals[0](); await tick(); await tick();
    assert.equal(h.events.length,0); assert.equal(h.q('#count').textContent,'1');
  } finally { h.close(); }
});


test('network diagnostic failure keeps rendered images and updates the hint', async () => {
  const h = await harness(snapshot([image(1)])); try {
    const tile = h.q('.tile');
    h.emit({...snapshot([image(1)]), network:{urls:['http://10.23.40.5:8765'],
      address_detected:true,message:'地址重新检测暂时失败，服务继续运行'}});
    assert.equal(h.q('.tile'),tile);
    assert.equal(h.q('#count').textContent,'1');
    assert.match(h.q('#network-detail').textContent,/服务继续运行/);
    assert.match(h.q('#network-detail').textContent,/10\.23\.40\.5/);
  } finally { h.close(); }
});

const uploadSnapshot = () => ({...snapshot(), upload:{enabled:true,max_bytes:32*1048576}});
function xhrHarness() {
  const requests = [];
  class XHR {
    constructor(){ this.upload={}; this.headers={}; requests.push(this); }
    open(method,url){ this.method=method; this.url=url; }
    setRequestHeader(k,v){ this.headers[k]=v; }
    send(file){ this.file=file; }
    finish(status=201,result={ok:true}){ this.status=status;this.responseText=JSON.stringify(result);this.onload(); }
  }
  return {requests, XHR};
}
function selectFiles(h, files) {
  const input=h.q('#photo-input');
  Object.defineProperty(input,'files',{value:files,configurable:true});
  input.dispatchEvent(new h.w.Event('change'));
}
function photo(h,name='照片.png',size=4){ return new h.w.File([new Uint8Array(size)],name,{type:'image/png'}); }

test('photo picker uses compatible MIME types, multiple, and a direct tap', async () => {
  const h=await harness(uploadSnapshot());try {
    const input=h.q('#photo-input'); let clicks=0;
    input.click=()=>clicks++;
    h.q('#upload').click();
    assert.equal(clicks,1);assert.equal(input.multiple,true);
    assert.equal(input.accept,'image/jpeg,image/png,image/webp');
    assert.equal(input.hasAttribute('capture'),false);
    assert.match(h.q('#upload-hint').textContent,/32 MiB/);
    assert.match(h.q('#upload-hint').textContent,/与电脑截图保存到同一文件夹/);
  } finally {h.close();}
});
test('multiple photos send sequentially and only report success after saved response', async () => {
  const x=xhrHarness(),h=await harness(uploadSnapshot(),{xhr:x.XHR});try {
    const a=photo(h),b=photo(h,'第二张.png'); selectFiles(h,[a,b]);
    assert.equal(x.requests.length,1);assert.equal(h.q('#upload').disabled,true);
    x.requests[0].upload.onprogress({lengthComputable:true,loaded:4,total:4});
    assert.match(h.q('#upload-status').textContent,/正在保存/);
    assert.equal(x.requests[0].method,'POST');assert.equal(x.requests[0].url,'/api/upload');
    assert.equal(x.requests[0].headers['X-SnipGallery-Upload'],'1');
    assert.equal(x.requests[0].file,a);
    x.requests[0].finish();await tick();
    assert.equal(x.requests.length,2);x.requests[1].finish();await tick();await tick();
    assert.match(h.q('#upload-status').textContent,/已上传 2 \/ 2/);
    assert.equal(h.q('#upload').disabled,false);assert.equal(h.q('#upload-progress').hidden,true);
    assert.equal(h.q('#retry-upload').hidden,true);
  }finally{h.close();}
});
test('partial batch failure continues and retry resends only unsuccessful files', async () => {
  const x=xhrHarness(),h=await harness(uploadSnapshot(),{xhr:x.XHR});try {
    const a=photo(h),b=photo(h,'failed.png');selectFiles(h,[a,b]);
    x.requests[0].finish();await tick();x.requests[1].finish(507,{error:'空间不足'});await tick();await tick();
    assert.match(h.q('#upload-status').textContent,/已上传 1 \/ 2/);
    assert.match(h.q('#upload-errors').textContent,/空间不足/);
    assert.equal(h.q('#retry-upload').hidden,false);h.q('#retry-upload').click();
    assert.equal(x.requests[2].file,b);x.requests[2].finish();await tick();
    assert.match(h.q('#upload-status').textContent,/已上传 1 \/ 1/);
  }finally{h.close();}
});
test('canceling picker makes no request; the same file can be selected again', async () => {
  const x=xhrHarness(),h=await harness(uploadSnapshot(),{xhr:x.XHR});try {
    selectFiles(h,[]);assert.equal(x.requests.length,0);
    const a=photo(h);selectFiles(h,[a]);x.requests[0].finish();await tick();
    selectFiles(h,[a]);assert.equal(x.requests.length,2);x.requests[1].finish();await tick();
    assert.equal(h.q('#photo-input').value,'');
  }finally{h.close();}
});
test('zero and oversized photos fail before transport without blocking next valid photo', async () => {
  const x=xhrHarness(),h=await harness({...uploadSnapshot(),upload:{enabled:true,max_bytes:4}},{xhr:x.XHR});try {
    selectFiles(h,[photo(h,'empty.png',0),photo(h,'large.png',5),photo(h)]);
    assert.equal(x.requests.length,1);x.requests[0].finish();await tick();await tick();
    assert.match(h.q('#upload-status').textContent,/已上传 1 \/ 3/);
    assert.equal(h.q('#upload-errors').children.length,2);
    assert.match(h.q('#upload-errors').children[0].textContent,/文件为空/);
    assert.match(h.q('#upload-errors').children[1].textContent,/超过单张上限 4 字节/);
  }finally{h.close();}
});
test('transport failure and invalid response never claim successful upload', async () => {
  const x=xhrHarness(),h=await harness(uploadSnapshot(),{xhr:x.XHR});try {
    selectFiles(h,[photo(h),photo(h)]);x.requests[0].ontimeout();await tick();
    x.requests[1].status=200;x.requests[1].responseText='<html>error</html>';x.requests[1].onload();await tick();await tick();
    assert.match(h.q('#upload-status').textContent,/已上传 0 \/ 2/);
    assert.match(h.q('#upload-errors').textContent,/检查图库/);
    assert.equal(h.q('#upload').disabled,false);
  }finally{h.close();}
});
test('upload failure text and filenames cannot insert HTML', async () => {
  const x=xhrHarness(),h=await harness(uploadSnapshot(),{xhr:x.XHR});try {
    selectFiles(h,[photo(h,'<img src=x onerror=alert(1)>.png')]);
    x.requests[0].finish(415,{error:'<img src=x onerror=alert(2)>'});await tick();
    assert.equal(h.q('#upload-errors img'),null);
    assert.match(h.q('#upload-errors').textContent,/<img/);
  }finally{h.close();}
});
test('SSE updates during upload retain the photo queue and existing draggable nodes', async () => {
  const x=xhrHarness(),h=await harness({...uploadSnapshot(),images:[image(1)]},{xhr:x.XHR});try {
    const node=h.q('.tile');selectFiles(h,[photo(h)]);
    h.emit({...uploadSnapshot(),version:2,images:[image(2),image(1)]});
    assert.equal(h.q('#grid').children[1],node);assert.equal(h.q('#upload').disabled,true);
    assert.equal(node.querySelector('img').draggable,true);x.requests[0].finish();await tick();
  }finally{h.close();}
});
test('unavailable upload directory disables upload while keeping existing gallery', async () => {
  const h=await harness(snapshot([image(1)]));try {
    assert.equal(h.q('#upload').disabled,true);assert.equal(h.q('#grid').children.length,1);
    assert.match(h.q('#upload-hint').textContent,/截图浏览不受影响/);
  }finally{h.close();}
});


test('directory change during an upload is reported and can be retried', async () => {
  const x=xhrHarness(),h=await harness(uploadSnapshot(),{xhr:x.XHR});try {
    const a=photo(h);selectFiles(h,[a]);
    x.requests[0].finish(409,{error:'保存目录已更换，本张照片尚未保存，请重试。'});
    await tick();await tick();
    assert.match(h.q('#upload-status').textContent,/已上传 0 \/ 1/);
    assert.match(h.q('#upload-errors').textContent,/目录已更换/);
    h.q('#retry-upload').click();assert.equal(x.requests[1].file,a);
    x.requests[1].finish();await tick();
    assert.match(h.q('#upload-status').textContent,/已上传 1 \/ 1/);
  }finally{h.close();}
});
