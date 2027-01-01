/* panoview.js - panorama viewer core of dativ.at (HDR gain-map packages and ordinary JPEG panoramas)
 *
 * One file, no dependencies. WebGPU when the browser has it (HDR output on HDR screens), WebGL2 otherwise
 * (ordinary panoramas look the same; HDR packages are shown in standard range).
 *
 *   <script src="/viewer/panoview.js"></script>
 *   const v = panoview.viewer('pano', {                 // element or its id
 *     src: 'panos/x/pano.json',                          // a pano.json (gallery format or hdrpano-gainmap package)
 *     // or, as with Pannellum: type: 'cubemap', cubeMap: [front, right, back, left, up, down]
 *     //                        type: 'equirectangular', panorama: 'pano.jpg'
 *     yaw: 0, pitch: 0, hfov: 90, minHfov: 30, maxHfov: 120,
 *     autoRotate: 0,                                     // deg/s, positive = to the left (as Pannellum); not given = as the
 *                                                        // pano.json says. It stops when the visitor takes over
 *     autoRotateInactivityDelay: -1,                     // ms without input until it turns again (-1 = not again)
 *     scenes: { id: { src | type/cubeMap/panorama, title, yaw, pitch, hfov, hotSpots: [...] } },
 *     default: { firstScene: 'id', sceneFadeDuration: 800, ... }   // defaults for all scenes
 *   });
 *   hot spot: { yaw, pitch, text, type: 'scene', sceneId, targetYaw, targetPitch, targetHfov }   ('same' / 'sameAzimuth')
 *          or { yaw, pitch, text, type: 'info', URL }   or { ..., clickHandlerFunc(event, clickHandlerArgs) }
 *
 * Methods (angles in degrees, as Pannellum): getYaw/setYaw(y, animMs), getPitch/setPitch, getHfov/setHfov,
 *   lookAt(pitch, yaw, hfov, animMs), getScene, loadScene(id, pitch, yaw, hfov), getConfig, getContainer,
 *   startAutoRotate(speed), stopAutoRotate, startOrientation, stopOrientation, isOrientationActive,
 *   toggleFullscreen, isLoaded, mouseEventToCoords(e) -> [pitch, yaw], getRenderer, on(type, fn), off(type, fn), destroy.
 * Events: load, scenechange (id), error (message), viewchange, zoomchange (hfov), animatefinished, fullscreenchange (bool).
 * Controls: drag (grab), wheel, two-finger zoom, keys (arrows / WASD turn, + - zoom, F full screen, V shift, P picture type, H hides
 *   buttons and panel), right mouse button turns towards the pointer (the further, the faster), double click = full screen,
 *   motion sensor button on phones. The fourth button (top left) swaps the two ways of dragging: left = turn, right = grab.
 * Panel (bottom left; exposure, projection, shift, view ...): panel: 'auto' (default) = open for HDR packages, collapsed for
 *   ordinary panoramas, in small viewers and in iframes; 'open' | 'closed' | false = none.  setPanel(open),
 *   setProjection('normal' | 'panini' | 'fisheye' | 'planet' | 'piranesi', { strength, shift }), getProjection().
 * Also shown: partial and cylindrical panoramas, flat pictures, light probes (angular map, mirror ball), Radiance .hdr files and
 *   ordinary pictures: src: 'x.hdr' | 'x.jpg'.  "Picture is" in the panel's list (key P) changes how the picture is read.
 * Two pictures: src + src2 = side by side with one camera and one exposure; compare: true = a package against its reference
 *   .hdr (keys B / space, button A/B).
 * Opening files: openFiles: true = drag & drop of files and package folders + a button "Open…" (showOpen: false hides it);
 *   dropText: html of the empty viewer.  Methods: openFiles([File, ...]), openDialog().
 * More options: vfov (start field of view, top to bottom), minVfov / maxVfov, keepVfov (resizing keeps the vertical field of
 *   view), evKeys (+ and - change the exposure instead of the zoom), details (technical lines in the panel), experimental
 *   (Piranesi button), rememberShift, fit 0..1 (screen fit for this visit), loading: false (the page shows its own loading
 *   screen: event 'progress' (bytes, total bytes) and 'prepare' (title)), checkUrl(URL) (may throw), data (instead of src).
 * More methods: getView(), setView({ yaw, pitch, fov | zoom, cx, cy, persp, strength, shift ... }), setStartView(view, ev),
 *   addButton(text, title, fn) -> element in the panel, toast(text), setPictureType('sph' | 'cyl' | 'flat' | 'angular' | 'mirror').
 * Over HDR pictures the viewer draws its own mouse pointer (Windows shows a dark box around its own); off: hdrCursor: false.
 */
(function () {
  'use strict';
  const VERSION = '0.4.3';
  const D2R = Math.PI / 180;
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const wrap180 = (d) => ((d + 180) % 360 + 360) % 360 - 180;
  const isNum = (x) => typeof x === 'number' && Number.isFinite(x);
  const COARSE = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
  // cube layers (+X, -X, +Y, -Y, +Z, -Z) <- Pannellum face files (0 front, 1 right, 2 back, 3 left, 4 up, 5 down), for a
  // direction with z flipped (ahead = +z, the usual cube map frame; Pannellum does the same)
  const P_LAYER = [1, 3, 4, 5, 0, 2];

  // ------------------------------------------------------------------ styles
  const CSS = `
.pv-root{position:relative;overflow:hidden;background:#000;touch-action:none;user-select:none;-webkit-user-select:none;outline:none;color:#eee;font:13px/1.4 "Segoe UI",system-ui,sans-serif}
.pv-root canvas.pv-c{position:absolute;inset:0;width:100%;height:100%;display:block;cursor:grab}
.pv-root.pv-drag canvas.pv-c{cursor:grabbing}.pv-root.pv-spin canvas.pv-c{cursor:move}
.pv-ctl{position:absolute;top:8px;left:8px;display:flex;flex-direction:column;gap:4px;z-index:4}
.pv-ctl button{width:30px;height:30px;padding:0;border:1px solid rgba(255,255,255,.28);border-radius:5px;background:rgba(0,0,0,.5);color:#eee;font:17px/1 system-ui,sans-serif;cursor:pointer;display:flex;align-items:center;justify-content:center}
.pv-ctl button:hover{background:rgba(0,0,0,.75);color:#fff;border-color:#e0b43a}.pv-ctl button.pv-on{border-color:#e0b43a;color:#e0b43a}
.pv-ctl button svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.pv-root.pv-steer canvas.pv-c{cursor:move}.pv-root.pv-steer.pv-drag canvas.pv-c{cursor:grabbing}
.pv-root.pv-bare .pv-ctl,.pv-root.pv-bare .pv-panel{display:none}
.pv-panel{position:absolute;left:12px;bottom:12px;width:434px;max-width:calc(100% - 24px);box-sizing:border-box;z-index:4;display:flex;flex-direction:column;text-align:left;color:#ddd;font:13px/1.4 system-ui,sans-serif}
.pv-low .pv-panel:not(.pv-folded){left:48px;max-width:calc(100% - 60px)}
.pv-fold{align-self:flex-start;margin:0 0 4px;padding:3px 16px 4px;background:rgba(0,0,0,.6);border:0;border-radius:6px;color:#bbb;font-size:16px;line-height:20px;cursor:pointer}
.pv-fold:hover{color:#fff;background:rgba(0,0,0,.8)}
.pv-panel.pv-folded{width:auto}.pv-panel.pv-folded .pv-fold{margin:0}.pv-panel.pv-folded .pv-box{display:none}
.pv-box{background:rgba(0,0,0,.6);backdrop-filter:blur(6px);padding:10px 12px;border-radius:8px;display:flex;flex-direction:column;gap:6px;overflow:auto;touch-action:pan-y}
.pv-r{display:flex;align-items:center;gap:6px;flex-wrap:wrap;flex:none}.pv-r[hidden],.pv-r>[hidden]{display:none}
.pv-r label{width:64px;color:#999;line-height:1.1}.pv-r input[type=range]{flex:1;min-width:0;margin:2px}
.pv-r output{width:44px;text-align:right;font-variant-numeric:tabular-nums;cursor:text;border-bottom:1px dotted #555}
.pv-r input.pv-num{width:44px;box-sizing:border-box;text-align:right;font:inherit;color:#fff;background:#111;border:1px solid #c9a227;border-radius:3px;padding:0 3px}
.pv-r button,.pv-r select{background:#222;color:#ddd;border:1px solid #444;border-radius:5px;padding:3px 8px;font:inherit;cursor:pointer}
.pv-r button:hover{border-color:#888}.pv-r button.pv-on{background:#c9a227;color:#000;border-color:#c9a227}
.pv-r .pv-vf{color:#999;white-space:nowrap}.pv-r .pv-vf output{color:#ddd}
.pv-info2{color:#888;font-size:12px;white-space:pre-line}.pv-r select{max-width:124px;padding:2px 4px}
.pv-exp{color:#999;flex:none}.pv-exp summary{cursor:pointer;font-size:12px;color:#888}.pv-exp[open]{display:flex;flex-direction:column;gap:6px}.pv-exp[hidden]{display:none}
.pv-ab,.pv-side{position:absolute;top:12px;transform:translateX(-50%);max-width:44%;padding:4px 12px;border-radius:6px;background:rgba(0,0,0,.6);font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;pointer-events:none;z-index:3}
.pv-ab[hidden],.pv-side[hidden],.pv-drop[hidden],.pv-toast[hidden]{display:none}
.pv-drop{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;flex-direction:column;gap:8px;color:#888;font-size:15px;pointer-events:none;text-align:center;padding:16px;z-index:2}
.pv-drop b{color:#ddd;font-size:20px}.pv-drop .pv-ok{color:#9fc79f}.pv-drop .pv-no{color:#d9a0a0}
.pv-drop.pv-over{background:rgba(201,162,39,.12);outline:3px dashed #c9a227;outline-offset:-12px}
.pv-toast{position:absolute;left:50%;top:18px;transform:translateX(-50%);width:max-content;max-width:min(680px,90%);box-sizing:border-box;z-index:20;pointer-events:none;background:rgba(60,20,20,.92);color:#f2d0d0;border:1px solid #a55;border-radius:6px;padding:10px 16px;font-size:14px}.pv-help{color:#777;font-size:11px}
.pv-hsl{position:absolute;inset:0;pointer-events:none;z-index:3;overflow:hidden}
.pv-hs{position:absolute;left:0;top:0;width:30px;height:30px;margin:-15px 0 0 -15px;border-radius:50%;pointer-events:auto;cursor:pointer;background:rgba(0,0,0,.45);border:2px solid #e0b43a;box-shadow:0 0 6px rgba(0,0,0,.7);box-sizing:border-box;will-change:transform}
.pv-hs::after{content:"";position:absolute;left:50%;top:50%;width:8px;height:8px;margin:-6px 0 0 -4px;border:solid #e0b43a;border-width:3px 3px 0 0;transform:rotate(-45deg)}
.pv-hs.pv-info::after{content:"i";border:0;transform:none;width:auto;height:auto;margin:0;left:0;right:0;top:3px;text-align:center;color:#e0b43a;font:bold 15px/20px Georgia,serif}
.pv-hs:hover{background:rgba(224,180,58,.35)}
.pv-tip{position:absolute;bottom:36px;left:50%;transform:translateX(-50%);white-space:nowrap;padding:4px 9px;border-radius:4px;background:rgba(0,0,0,.78);color:#fff;font-size:13px;opacity:0;transition:opacity .15s;pointer-events:none}
.pv-hs:hover .pv-tip,.pv-hs:focus .pv-tip{opacity:1}
.pv-load{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);z-index:5;text-align:center;color:#ccc;pointer-events:none;transition:opacity .4s}
.pv-load.pv-gone{opacity:0}.pv-load i{display:block;width:160px;height:3px;margin:8px auto 0;background:rgba(255,255,255,.18)}
.pv-load i b{display:block;height:100%;width:0;background:#e0b43a;transition:width .15s}
.pv-err{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;text-align:center;padding:20px;z-index:6;background:#111;color:#ddd}
`;
  function addStyle() {
    if (document.getElementById('pv-style')) return;
    const s = document.createElement('style');
    s.id = 'pv-style'; s.textContent = CSS;
    document.head.appendChild(s);
  }
  const ICON = {
    plus: '<svg viewBox="0 0 16 16"><path d="M8 3v10M3 8h10"/></svg>',
    minus: '<svg viewBox="0 0 16 16"><path d="M3 8h10"/></svg>',
    grab: '<svg viewBox="0 0 16 16"><path d="M4.6 9V4.4a1.1 1.1 0 0 1 2.2 0V8M6.8 7V2.9a1.1 1.1 0 0 1 2.2 0V7M9 7.2V3.6a1.1 1.1 0 0 1 2.2 0V8M11.2 8V5.4a1.1 1.1 0 0 1 2.2 0V10c0 3-1.8 4.6-4.4 4.6-2.2 0-3.2-.9-4.2-2.6L2.6 8.9a1.1 1.1 0 0 1 2-1"/></svg>',
    steer: '<svg viewBox="0 0 16 16"><path d="M8 1.5v13M1.5 8h13M6 3.5l2-2 2 2M6 12.5l2 2 2-2M3.5 6l-2 2 2 2M12.5 6l2 2-2 2"/></svg>',
    full: '<svg viewBox="0 0 16 16"><path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4"/></svg>',
    gyro: '<svg viewBox="0 0 16 16"><rect x="5" y="1.5" width="6" height="13" rx="1.2"/><path d="M1.5 5.5a8 8 0 0 0 0 5M14.5 5.5a8 8 0 0 1 0 5"/></svg>',
  };

  // ------------------------------------------------------------------ mouse pointer for HDR output
  // Own mouse pointer for HDR output. Windows blends its pointer into Chrome's HDR picture inside a small box that is
  // limited to ordinary white: over brighter areas the box shows as a dark rectangle. So the system pointer is hidden
  // and a small drawing follows the mouse. host: element that gets the pointer; on(): HDR output right now?
  // shape(target): 'arrow' | 'hand' | 'grab' | 'grabbing' | 'move' | 'cross' | null (null = system pointer)
  // Same code in viewer/panoview.js and reel/reel.html (source: dev/hdr_cursor.js).
  function hdrCursor(host, on, shape) {
    const hand = (top) => {                                    // fingers = thick round strokes: black below, white above
      const d = [11, 14.7, 18.4, 22].map((x, i) => `M${x} 18V${top[i]}`).join('') + (top[4] ? 'M11 21.5L6.8 16.5' : 'M11 20L8.6 17.6');
      const palm = 'M11 17H22V21C22 24.6 19.8 26.5 16.8 26.5C13.8 26.5 12.6 25 11 22Z';
      const gaps = [12.85, 16.55, 20.2].map((x, i) => `M${x} ${Math.max(top[i], top[i + 1]) + 0.5}V17`).join('');
      return `<g stroke-linecap="round" stroke-linejoin="round"><path d="${d}${palm}" stroke="#000" stroke-width="5.4" fill="none"/>`
        + `<path d="${d}" stroke="#fff" stroke-width="3.2" fill="none"/><path d="${palm}" stroke="#fff" stroke-width="3.2" fill="#fff"/>`
        + `<path d="${gaps}" stroke="#000" stroke-width=".9" fill="none"/></g>`;
    };
    const lines = (d) => `<g fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="${d}" stroke="#000" stroke-width="4.2"/><path d="${d}" stroke="#fff" stroke-width="1.8"/></g>`;
    const ART = {                                              // [drawing on 32 x 32, hot spot x, y]
      arrow: ['<path d="M4 3V20.5L8.2 16.6L11 23.2L14 21.9L11.2 15.4H17Z" fill="#fff" stroke="#000" stroke-width="1.4" stroke-linejoin="round"/>', 4, 3],
      hand: [hand([5, 12, 12.8, 14, 1]), 11, 4],
      grab: [hand([7.5, 5.8, 6.8, 10, 1]), 16, 16],
      grabbing: [hand([13.2, 12.4, 12.8, 14, 0]), 16, 16],
      move: [lines('M16 5V27M5 16H27M13 8L16 5L19 8M13 24L16 27L19 24M8 13L5 16L8 19M24 13L27 16L24 19'), 16, 16],
      cross: [lines('M16 6V26M6 16H26'), 16, 16],
    };
    if (!document.getElementById('hdr-cursor-style')) {
      const s = document.createElement('style'); s.id = 'hdr-cursor-style';
      s.textContent = '.hdr-cursor-on,.hdr-cursor-on *{cursor:none!important}'
        + '.hdr-cursor{position:absolute;left:0;top:0;width:32px;height:32px;display:none;pointer-events:none;z-index:2147483647;will-change:transform}'
        + '.hdr-cursor-on>.hdr-cursor{display:block}.hdr-cursor svg{display:block;width:32px;height:32px}';
      document.head.append(s);
    }
    const el = document.createElement('div'); el.className = 'hdr-cursor'; el.setAttribute('aria-hidden', 'true'); host.append(el);
    let now = '';
    const off = () => host.classList.remove('hdr-cursor-on');
    const move = (e) => {
      const r = host.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
      const s = e.pointerType === 'mouse' && x >= 0 && y >= 0 && x < r.width && y < r.height && on() ? shape(e.target) : null;
      if (!s) { off(); return; }
      if (s !== now) { el.innerHTML = `<svg viewBox="0 0 32 32">${ART[s][0]}</svg>`; now = s; }
      el.style.transform = `translate(${x - host.clientLeft - ART[s][1]}px,${y - host.clientTop - ART[s][2]}px)`;
      host.classList.add('hdr-cursor-on');
    };
    for (const t of ['pointermove', 'pointerdown', 'pointerup', 'pointerover']) host.addEventListener(t, move);
    for (const t of ['pointerleave', 'pointercancel']) host.addEventListener(t, off);
    return () => {
      for (const t of ['pointermove', 'pointerdown', 'pointerup', 'pointerover']) host.removeEventListener(t, move);
      for (const t of ['pointerleave', 'pointercancel']) host.removeEventListener(t, off);
      off(); el.remove();
    };
  }

  // ------------------------------------------------------------------ loading helpers
  // always ask the server whether a file has changed (304 = no new download): after a picture has been replaced the browser would
  // otherwise mix its old base.webp / gain.webp with the new pano.json
  const FRESH = { cache: 'no-cache' };
  async function fetchBlob(url, onProgress) {
    if (url instanceof Blob) { if (onProgress) onProgress(url.size, url.size); return url; }
    const r = await fetch(url, FRESH);
    if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
    const total = +r.headers.get('content-length') || 0;
    if (!r.body || !onProgress) return r.blob();
    const reader = r.body.getReader(), parts = [];
    let got = 0;
    onProgress(0, total);
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      parts.push(value); got += value.length; onProgress(got, total);
    }
    return new Blob(parts, { type: r.headers.get('content-type') || '' });
  }
  const BMP_OPT = { colorSpaceConversion: 'none', premultiplyAlpha: 'none' };
  async function bitmap(src, maxSide, crop) {      // src: Blob or ImageBitmap; crop: [x, y, w, h]
    let w = crop ? crop[2] : src.width, h = crop ? crop[3] : src.height;
    if (!crop && src instanceof Blob) {               // size unknown yet: decode once, then resize if needed
      const b = await createImageBitmap(src, BMP_OPT);
      if (Math.max(b.width, b.height) <= maxSide) return b;
      w = b.width; h = b.height; src = b;
    }
    const opt = { ...BMP_OPT };
    if (Math.max(w, h) > maxSide) {
      const s = maxSide / Math.max(w, h);
      Object.assign(opt, { resizeWidth: Math.max(1, Math.round(w * s)), resizeHeight: Math.max(1, Math.round(h * s)), resizeQuality: 'high' });
    }
    const out = crop ? await createImageBitmap(src, crop[0], crop[1], crop[2], crop[3], opt) : await createImageBitmap(src, opt);
    if (!crop && src.close && src !== out) src.close();
    return out;
  }
  const dirOf = (url) => url.replace(/[^/]*$/, '');

  // ------------------------------------------------------------------ Radiance .hdr -> raw RGBE bytes (made linear on the GPU)
  function decodeRGBE(buf) {
    const d = new Uint8Array(buf);
    let p = 0;
    const readLine = () => {
      let s = '';
      while (p < d.length && d[p] !== 10) s += String.fromCharCode(d[p++]);
      p++;
      return s;
    };
    if (!readLine().startsWith('#?')) throw new Error('Not a Radiance .hdr file');
    let format = '', exposure = 1;
    for (;;) {
      if (p >= d.length) throw new Error('Truncated header');
      const l = readLine();
      if (l === '') break;
      if (l.startsWith('FORMAT=')) format = l.slice(7).trim();
      else if (l.startsWith('EXPOSURE=')) exposure *= parseFloat(l.slice(9));
    }
    if (format && format !== '32-bit_rle_rgbe') throw new Error('Unsupported format: ' + format);
    const res = readLine().trim();
    const m = /^-Y\s+(\d+)\s+\+X\s+(\d+)$/.exec(res);
    if (!m) throw new Error('Unsupported image orientation: ' + res);
    const H = +m[1], W = +m[2];
    const out = new Uint8Array(W * H * 4);
    for (let y = 0; y < H; y++) {
      const o = y * W * 4;
      if (p + 4 > d.length) throw new Error(`Truncated data at line ${y}`);
      const newRLE = W >= 8 && W <= 0x7fff && d[p] === 2 && d[p + 1] === 2 && !(d[p + 2] & 0x80);
      if (newRLE) {
        if (((d[p + 2] << 8) | d[p + 3]) !== W) throw new Error(`Bad scanline width at line ${y}`);
        p += 4;
        for (let c = 0; c < 4; c++) {
          let x = 0;
          while (x < W) {
            let n = d[p++];
            if (n > 128) {
              n -= 128;
              if (x + n > W) throw new Error(`Bad run at line ${y}`);
              const v = d[p++];
              for (let k = 0; k < n; k++) out[o + (x++) * 4 + c] = v;
            } else {
              if (n === 0 || x + n > W) throw new Error(`Bad dump at line ${y}`);
              for (let k = 0; k < n; k++) out[o + (x++) * 4 + c] = d[p++];
            }
          }
        }
      } else {
        // flat or old-style RLE scanline
        let x = 0, shift = 0;
        while (x < W) {
          if (p + 4 > d.length) throw new Error(`Truncated data at line ${y}`);
          const r = d[p], g = d[p + 1], b = d[p + 2], e = d[p + 3];
          p += 4;
          if (r === 1 && g === 1 && b === 1 && x > 0) {
            const cnt = e << shift;
            if (x + cnt > W) throw new Error(`Bad old-style run at line ${y}`);
            for (let k = 0; k < cnt; k++, x++) out.copyWithin(o + x * 4, o + (x - 1) * 4, o + x * 4);
            shift += 8;
          } else {
            out[o + x * 4] = r; out[o + x * 4 + 1] = g; out[o + x * 4 + 2] = b; out[o + x * 4 + 3] = e;
            x++; shift = 0;
          }
        }
      }
    }
    return { width: W, height: H, data: out, exposure };
  }

  // Subsampled statistics: max luminance and log-average (for auto exposure)
  function rgbeStats(img, step = 7) {
    const { data } = img;
    let max = 0, logSum = 0, n = 0;
    for (let i = 0; i < data.length; i += 4 * step) {
      const e = data[i + 3];
      if (e === 0) continue;
      const f = Math.pow(2, e - 136);
      const L = (0.2126 * (data[i] + 0.5) + 0.7152 * (data[i + 1] + 0.5) + 0.0722 * (data[i + 2] + 0.5)) * f;
      if (L > max) max = L;
      logSum += Math.log2(Math.max(L, 1e-6)); n++;
    }
    const logAvg = n ? Math.pow(2, logSum / n) : 1;
    return { max, logAvg, autoEV: Math.log2(0.18 / logAvg) };
  }

  // ------------------------------------------------------------------ what is shown
  // kind of picture: 'sph' (full or partial sphere), 'cyl' (cylinder), 'flat' (ordinary picture), light probes: 'angular'
  // (Debevec's angular map), 'mirror' (photo of a chrome ball).  sph: hspan / vspan = angle covered (rad);
  // cyl: hspan = angle covered, vspan = height / width * hspan (height ~ tan(latitude), in units of the width)
  const KIND = { sph: 0, cyl: 1, flat: 2, angular: 3, mirror: 4 };
  const KIND_NAMES = { sph: '360°', cyl: 'Cylinder', flat: 'Flat picture', angular: 'Angular map', mirror: 'Mirror ball' };
  const full = (kind) => ({ kind, hspan: 2 * Math.PI, vspan: Math.PI });
  const isDouble = (w, h) => Math.abs(w - 2 * h) <= 2;                       // 2:1 = a full sphere
  function pictureOf(m) {                                                    // from pano.json: projection, hfov, vfov
    const k = m.projection || 'spherical', W = m.width || 2, H = m.height || 1;
    if (k === 'flat' || k === 'angular' || k === 'mirror') return full(k);
    const hspan = clamp(+m.hfov || 360, 5, 360) * D2R;
    if (k === 'cylindrical') return { kind: 'cyl', hspan, vspan: H / W * hspan };
    if (k !== 'spherical') throw new Error(`projection "${k}" is not supported by this viewer`);
    return { kind: 'sph', hspan, vspan: clamp(+m.vfov || (m.hfov ? m.hfov * H / W : 180), 5, 180) * D2R };
  }
  const IMG_EXT = /\.(jpe?g|png|webp|avif)$/i, HDR_EXT = /\.(hdr|pic)$/i;
  const nameOf = (u) => { try { return decodeURIComponent(u.split('/').pop()); } catch (e) { return u; } };

  // hdrpano-gainmap package: meta = the parsed pano.json, base / gain: addresses or Blobs
  function packageSource(m, base, gain) {
    if (m.format !== 'hdrpano-gainmap') throw new Error('pano.json: unknown format ' + m.format);
    const hasGain = !!(m.gain && gain), preset = isNum(m.viewExposure);      // viewExposure = the author's start exposure
    const out = { meta: m, title: m.title, pic: pictureOf(m), w: m.width, h: m.height, hdr: hasGain, preset,
      gainParams: hasGain ? [m.gainMin, m.gainMax, m.gamma, m.offset, m.exposure] : null,
      ev: preset ? m.viewExposure : hasGain ? Math.round((m.exposure || 0) * 10) / 10 : 0, flipZ: false, start: {} };
    const v = m.view, n = (x) => (x === undefined || x === null || !Number.isFinite(+x) ? undefined : +x);
    if (v && (n(v.yaw) !== undefined || n(v.zoom) !== undefined))
      out.start = { yaw: n(v.yaw), pitch: n(v.pitch), vfov: n(v.fov), persp: v.persp, strength: n(v.strength), shift: n(v.shift),
        middle: n(v.middle), soft: n(v.soft), zoom: n(v.zoom), cx: n(v.cx), cy: n(v.cy) };
    out.files = [base]; out.gain = hasGain ? [gain] : null;
    if (m.cube) { out.kind = 'cube'; out.atlas = m.cube; } else out.kind = 'equi';
    return out;
  }
  // an ordinary picture: pic stays open until its size is known (2:1 = a full sphere, anything else is flat)
  const plainSource = (file, title) => ({ meta: null, title, pic: null, kind: 'equi', files: [file], gain: null, gainParams: null, ev: 0, start: {}, flipZ: false });
  const rgbeSource = (file, title) => ({ meta: null, title, pic: null, kind: 'rgbe', files: [file], gain: null, gainParams: null, hdr: true, ev: 0, start: {}, flipZ: false });

  // A scene's picture source, from a config: { src } (pano.json, .hdr or a picture), { data: { meta, base, gain } |
  // { hdr, name } | { image, name } } (addresses, data: URLs or Blobs), or Pannellum's type / cubeMap / panorama.
  // check(address) may throw (addresses that must not be shown).
  async function resolveSource(sc, check) {
    if (sc.data) {
      const d = sc.data;
      if (d.hdr) return rgbeSource(d.hdr, d.name);
      if (d.image) return plainSource(d.image, d.name);
      return packageSource(d.meta, d.base, d.gain);
    }
    if (sc.src) {
      const at = new URL(sc.src, document.baseURI);
      const ok = (u) => { const x = new URL(u, at); if (check) check(x); return x.href; };
      ok(at);
      if (HDR_EXT.test(at.pathname)) return rgbeSource(at.href, sc.title || nameOf(at.pathname));
      if (IMG_EXT.test(at.pathname)) return plainSource(at.href, sc.title || nameOf(at.pathname));
      const r = await fetch(at.href, FRESH);
      if (!r.ok) throw new Error(`${sc.src}: HTTP ${r.status}`);
      const m = await r.json(), base = dirOf(at.href);
      if (m.format === 'hdrpano-gainmap') {
        const out = packageSource(m, ok(m.base), m.gain ? ok(m.gain) : null);
        if (m.reference) out.reference = ok(m.reference);
        return out;
      }
      if (m.type === 'object') throw new Error('object movies are not panoramas');
      const start = { yaw: m.yaw, pitch: m.pitch };
      const out = { meta: m, title: m.title, pic: full('sph'), gain: null, gainParams: null, ev: 0, start,
        minHfov: m.minHfov, maxHfov: m.maxHfov, flipZ: true };
      if (m.type === 'cubemap') { out.kind = 'cube'; out.files = [0, 1, 2, 3, 4, 5].map((i) => base + i + '.jpg'); }
      else if (m.type === 'equirectangular') { out.kind = 'equi'; out.files = [base + (m.file || 'pano.jpg')]; }
      else throw new Error(`${sc.src}: unknown panorama type "${m.type}"`);
      return out;
    }
    const out = { meta: null, title: sc.title, pic: { kind: 'sph', hspan: (sc.haov || 360) * D2R, vspan: (sc.vaov || 180) * D2R }, gain: null,
      gainParams: null, ev: 0, start: {}, flipZ: true };
    if (sc.type === 'cubemap' && Array.isArray(sc.cubeMap) && sc.cubeMap.length === 6) { out.kind = 'cube'; out.files = sc.cubeMap.slice(); }
    else if ((sc.type || 'equirectangular') === 'equirectangular' && sc.panorama) { out.kind = 'equi'; out.files = [sc.panorama]; }
    else throw new Error('no panorama given (src, or type + cubeMap / panorama)');
    return out;
  }

  // ------------------------------------------------------------------ shaders
  // uniforms (7 x vec4):  a: yaw, pitch, roll, tan(vfov/2)   b: aspect, lod, hspan, vspan
  //   c: exposure factor, peak, knee, texture (0 = sRGB picture, 1 = sRGB + gain map, 2 = linear light)
  //   d: gainMin, gainMax, gamma, offset   e: encoding exposure, flipZ, screen fit 0..1, 0
  //   f: projection (0 normal, 1 Piranesi, 2 Panini, 3 fisheye, 4 little planet), strength, shift (tan), half angle
  //   g: kind of picture (KIND), Piranesi: half width of the normal middle, strength and exponent of the squeeze beyond it
  //   flat pictures: a = position (0..1) in the middle of the window, 0, half window height in picture heights; g.y = picture aspect
  const WGSL = (cube) => /* wgsl */`
struct VO { @builtin(position) p: vec4f, @location(0) uv: vec2f };
@vertex fn vs(@builtin(vertex_index) i: u32) -> VO {
  var pos = array<vec2f, 3>(vec2f(-1.0, -1.0), vec2f(3.0, -1.0), vec2f(-1.0, 3.0));
  var o: VO; o.p = vec4f(pos[i], 0.0, 1.0); o.uv = pos[i] * 0.5 + 0.5; return o;
}
struct U { a: vec4f, b: vec4f, c: vec4f, d: vec4f, e: vec4f, f: vec4f, g: vec4f };
@group(0) @binding(0) var<uniform> u: U;
@group(0) @binding(1) var baseT: ${cube ? 'texture_cube<f32>' : 'texture_2d<f32>'};
@group(0) @binding(2) var gainT: ${cube ? 'texture_cube<f32>' : 'texture_2d<f32>'};
@group(0) @binding(3) var smp: sampler;
const PI = 3.14159265358979;
fn dec(v: vec3f) -> vec3f { return select(pow((v + 0.055) / 1.055, vec3f(2.4)), v / 12.92, v <= vec3f(0.04045)); }
fn enc(c: f32) -> f32 { let a = abs(c); return sign(c) * select(1.055 * pow(a, 1.0 / 2.4) - 0.055, 12.92 * a, a <= 0.0031308); }
fn lum(c: vec3f) -> f32 { return dot(c, vec3f(0.2126, 0.7152, 0.0722)); }
// direction (camera frame, -z = ahead) for a point p of the normal picture plane (p = tan of the angles)
fn camDir(p: vec2f) -> vec3f {
  let m = u.f.x;
  if (m > 2.5) {
    let r = length(p) / u.a.w;
    if (r < 1e-6) { return vec3f(0.0, 0.0, -1.0); }
    var th = r * u.f.w;
    if (m > 3.5) { th = 2.0 * atan(r * tan(0.5 * u.f.w)); }
    return vec3f(p / length(p) * sin(th), -cos(th));
  }
  // Piranesi's perspective trick (Bruno Postle), horizontally only - verticals stay vertical: along a facade / street, equal
  // elements are drawn as scaled copies (depth ~ -ln(x) instead of 1/x). Normal perspective for |x| < g.y. Outside, with
  // v = ln(|x| / g.y), the depth is (e^-v - w v^n) / g.y: equal to normal perspective up to the (n-1)th derivative at the
  // border, so the squeeze sets in gently and grows towards the edge (straight sideways just beyond it).
  if (m > 0.5 && m < 1.5) {
    let ax = abs(p.x); let rr = u.g.y; let t0 = 1.0 / max(ax, 1e-6);
    var t = t0;
    if (ax > rr) { let v = log(ax / rr); t = (exp(-v) - u.g.z * pow(v, u.g.w)) / rr; }
    let phi = atan2(1.0, mix(t0, t, u.f.y));        // horizontal angle from straight ahead (may pass 90 deg)
    let sc = select(1.0, ax / max(sin(phi), 1e-6), ax > 1e-5);
    return normalize(vec3f(sign(p.x) * sin(phi), p.y / sc, -cos(phi)));
  }
  if (m > 1.5) {
    let dd = u.f.y;
    let k = p.x * p.x / ((dd + 1.0) * (dd + 1.0));
    let disc = k * k * dd * dd - (k + 1.0) * (k * dd * dd - 1.0);
    let cl = (-k * dd + sqrt(max(disc, 0.0))) / (k + 1.0);
    let sc = (dd + 1.0) / (dd + cl);
    return normalize(vec3f(p / sc, -cl));
  }
  return normalize(vec3f(p, -1.0));
}
// linear light from the textures' values (gain map applied)
fn light(b: vec3f, g: vec3f) -> vec3f {
  if (u.c.w > 1.5) { return b; }
  var c = dec(b);
  if (u.c.w > 0.5) {
    let lg = u.d.x + pow(max(g, vec3f(1e-6)), vec3f(u.d.z)) * (u.d.y - u.d.x);
    c = max((c + u.d.w) * exp2(lg) - u.d.w, vec3f(0.0)) * exp2(-u.e.x);
  }
  return c;
}
${cube ? `fn pic(d: vec3f, lod: f32) -> vec3f {
  let r = select(d, vec3f(d.x, d.y, -d.z), u.e.y > 0.5);
  return light(textureSampleLevel(baseT, smp, r, lod).rgb, textureSampleLevel(gainT, smp, r, lod).rgb);
}` : `fn texel(uv: vec2f, lod: f32) -> vec3f {
  return light(textureSampleLevel(baseT, smp, uv, lod).rgb, textureSampleLevel(gainT, smp, uv, lod).rgb);
}
// where the direction d is in the picture (outside 0..1 = not covered)
fn place(d: vec3f) -> vec2f {
  let m = u.g.x;
  if (m > 2.5) {            // light probes: the middle of the picture = straight ahead (yaw 0)
    let q = vec3f(d.x, d.y, -d.z);
    var pr = vec2f(0.0);
    if (m < 3.5) { let r = length(q.xy); pr = select(vec2f(0.0), q.xy / r * acos(clamp(q.z, -1.0, 1.0)) / PI, r > 1e-6); }
    else { pr = normalize(q + vec3f(0.0, 1e-6, 1.0)).xy; }      // the ball's normal halves the angle between view and reflected ray
    return select(vec2f(-1.0), vec2f(0.5 + 0.5 * pr.x, 0.5 - 0.5 * pr.y), length(pr) <= 1.0);
  }
  var v = 0.5 - asin(clamp(d.y, -1.0, 1.0)) / u.b.w;
  if (m > 0.5) { v = 0.5 - (d.y / max(length(d.xz), 1e-6)) / u.b.w; }
  return vec2f(atan2(d.x, -d.z) / u.b.z + 0.5, v);
}`}
// the light around a point, for the screen fit
${cube ? `fn around(d: vec3f) -> vec3f {      // 3 x 3 taps, 1 deg apart, weights 1-2-1
  let lvl = max(round(log2(f32(textureDimensions(baseT).x) / 90.0)), 0.0);     // texels of about 1 deg
  let up = select(vec3f(0.0, 1.0, 0.0), vec3f(1.0, 0.0, 0.0), abs(d.y) > 0.9);
  let t1 = normalize(cross(d, up)); let t2 = cross(t1, d); let a = PI / 180.0;
  var sum = vec3f(0.0);
  for (var j = -1; j <= 1; j++) { for (var i = -1; i <= 1; i++) {
    sum += f32(2 - abs(i)) * f32(2 - abs(j)) * pic(normalize(d + t1 * (f32(i) * a) + t2 * (f32(j) * a)), lvl);
  } }
  return sum / 16.0;
}` : `fn around(uv: vec2f) -> vec3f {     // cubic B-spline (4 bilinear taps), texels of about 2 deg; flat: about 1/48 of the width
  let span = select(u.b.z, 1.6, u.g.x > 1.5 && u.g.x < 2.5);
  let want = max(f32(textureDimensions(baseT).x) / (180.0 * max(span, 0.1) / (2.0 * PI)), 1.0);
  let lvl = min(u32(max(round(log2(want)), 0.0)), textureNumLevels(baseT) - 1u); let lv = f32(lvl);
  let sz = vec2f(textureDimensions(baseT, lvl));
  let p = uv * sz - 0.5; let f = fract(p); let i = floor(p); let f2 = f * f; let f3 = f2 * f;
  let w0 = (1.0 - 3.0 * f + 3.0 * f2 - f3) / 6.0; let w1 = (4.0 - 6.0 * f2 + 3.0 * f3) / 6.0;
  let w2 = (1.0 + 3.0 * f + 3.0 * f2 - 3.0 * f3) / 6.0; let w3 = f3 / 6.0;
  let g0 = w0 + w1; let g1 = w2 + w3; let h0 = (i - 0.5 + w1 / g0) / sz; let h1 = (i + 1.5 + w3 / g1) / sz;
  return (texel(vec2f(h0.x, h0.y), lv) * g0.x + texel(vec2f(h1.x, h0.y), lv) * g1.x) * g0.y
       + (texel(vec2f(h0.x, h1.y), lv) * g0.x + texel(vec2f(h1.x, h1.y), lv) * g1.x) * g1.y;
}`}
// Screen fit ("Dynamic range", the same as in the showreel). tone(): a smooth curve in stops - mid tones stay, the highlights
// above the knee (1.5 stops below the screen's peak) keep the share r of their contrast, the deep shadows the share q.
// fit(): a little local tone mapping on top: the surround goes through the curve, the detail on it keeps its contrast; where
// a point differs much from its surround (an edge) it smoothly takes its own value - no halos
fn tone(x: f32, s: f32) -> f32 {
  let k = 0.4; let xk = log2(u.c.y) - 1.5 - 0.8 * s; let xd = log2(0.18) - 1.5;
  let r = max(0.02, 1.0 - 1.4 * s); let q = 1.0 - 0.5 * s;
  return x - (1.0 - r) * k * log2(1.0 + exp2((x - xk) / k)) + (1.0 - q) * k * log2(1.0 + exp2((xd - x) / k));
}
fn fit(c: vec3f, near: vec3f, s: f32) -> vec3f {
  let L = lum(c);
  if (L <= 1e-8) { return c; }
  let x = log2(L); let b0 = log2(max(lum(near) * u.c.x, 1e-8)); let e = x - b0;
  let b = b0 + e * smoothstep(1.25, 3.5, abs(e));
  return c * exp2(mix(tone(x, s), tone(b, s) + (x - b), 0.85) - x);
}
@fragment fn fs(in: VO) -> @location(0) vec4f {
  let ndc = in.uv * 2.0 - 1.0;
  var d = vec3f(0.0, 0.0, -1.0); var uv = vec2f(0.5); var c = vec3f(0.0);
  let flat = u.g.x > 1.5 && u.g.x < 2.5;
  if (flat) {
    uv = vec2f(u.a.x + ndc.x * u.a.w * u.b.x / u.g.y, u.a.y - ndc.y * u.a.w);
    let lo = (uv.x - 0.5) * 2.0 * PI; let la = (0.5 - uv.y) * PI;     // cube maps: the direction of this point, unrolled 2:1
    d = vec3f(sin(lo) * cos(la), sin(la), -cos(lo) * cos(la));
  } else {
    var p = vec2f(ndc.x * u.b.x * u.a.w, ndc.y * u.a.w);
    let cr = cos(u.a.z); let sr = sin(u.a.z);
    p = vec2f(p.x * cr - p.y * sr, p.x * sr + p.y * cr);
    d = camDir(vec2f(p.x, p.y + u.f.z));
    let cp = cos(u.a.y); let sp = sin(u.a.y);
    d = vec3f(d.x, d.y * cp - d.z * sp, d.y * sp + d.z * cp);
    let cy = cos(u.a.x); let sy = sin(u.a.x);
    d = vec3f(d.x * cy - d.z * sy, d.y, d.x * sy + d.z * cy);
    ${cube ? '' : 'uv = place(d);'}
  }
  if (all(uv >= vec2f(0.0)) && all(uv <= vec2f(1.0))) { c = ${cube ? 'pic(d, u.b.y)' : 'texel(uv, u.b.y)'} * u.c.x; }
  if (u.e.z > 0.0) { c = fit(c, around(${cube ? 'd' : 'uv'}), u.e.z); }
  let pk = u.c.y; let k = u.c.z; let L = lum(c);
  if (L > k && pk > k && u.e.z <= 0.0) { let t = (L - k) / (pk - k); c = c * ((k + (pk - k) * t / (1.0 + t)) / L); }
  c = clamp(c, vec3f(0.0), vec3f(pk));
  return vec4f(enc(c.r), enc(c.g), enc(c.b), 1.0);
}`;
  const MIP_WGSL = /* wgsl */`
struct VO { @builtin(position) p: vec4f, @location(0) uv: vec2f };
@vertex fn vs(@builtin(vertex_index) i: u32) -> VO {
  var pos = array<vec2f, 3>(vec2f(-1.0, -1.0), vec2f(3.0, -1.0), vec2f(-1.0, 3.0));
  var o: VO; o.p = vec4f(pos[i], 0.0, 1.0); o.uv = vec2f(pos[i].x * 0.5 + 0.5, 0.5 - pos[i].y * 0.5); return o;
}
@group(0) @binding(0) var src: texture_2d<f32>;
@group(0) @binding(1) var smp: sampler;
@fragment fn fs(in: VO) -> @location(0) vec4f { return textureSampleLevel(src, smp, in.uv, 0.0); }`;

  const PASS_VS = /* wgsl */`
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4f {
  var pos = array<vec2f, 3>(vec2f(-1.0, -1.0), vec2f(3.0, -1.0), vec2f(-1.0, 3.0)); return vec4f(pos[i], 0.0, 1.0);
}`;
  const RGBE_WGSL = PASS_VS + /* wgsl */`
@group(0) @binding(0) var src: texture_2d<u32>;
@fragment fn fs(@builtin(position) pos: vec4f) -> @location(0) vec4f {
  let t = textureLoad(src, vec2i(pos.xy), 0);
  if (t.a == 0u) { return vec4f(0.0, 0.0, 0.0, 1.0); }
  return vec4f(min((vec3f(t.rgb) + 0.5) * ldexp(1.0, i32(t.a) - 136), vec3f(65000.0)), 1.0);
}`;
  // gain map: hdr = ((sdr + o) * 2^g - o) / 2^exposure
  const GAIN_WGSL = PASS_VS + /* wgsl */`
struct G { a: vec4f, b: vec4f };   // a: gainMin, gainMax, gamma, offset   b: exposure
@group(0) @binding(0) var baseT: texture_2d<f32>;
@group(0) @binding(1) var gainT: texture_2d<f32>;
@group(0) @binding(2) var<uniform> g: G;
@group(0) @binding(3) var smp: sampler;
@fragment fn fs(@builtin(position) pos: vec4f) -> @location(0) vec4f {
  let v = textureLoad(baseT, vec2i(pos.xy), 0).rgb;
  let sdr = select(pow((v + 0.055) / 1.055, vec3f(2.4)), v / 12.92, v <= vec3f(0.04045));
  let gn = textureSampleLevel(gainT, smp, pos.xy / vec2f(textureDimensions(baseT)), 0.0).rgb;
  let lg = g.a.x + pow(max(gn, vec3f(1e-6)), vec3f(g.a.z)) * (g.a.y - g.a.x);
  return vec4f(min(max((sdr + g.a.w) * exp2(lg) - g.a.w, vec3f(0.0)) * exp2(-g.b.x), vec3f(65000.0)), 1.0);
}`;

  const GLSL_VS = `#version 300 es
out vec2 vuv;
void main() { vec2 p = vec2(gl_VertexID == 1 ? 3.0 : -1.0, gl_VertexID == 2 ? 3.0 : -1.0); vuv = p * 0.5 + 0.5; gl_Position = vec4(p, 0.0, 1.0); }`;
  const GLSL_FS = (cube) => `#version 300 es
precision highp float;
in vec2 vuv; out vec4 o;
uniform vec4 ua, ub, uc, ud, ue, uf, ug;
uniform ${cube ? 'samplerCube' : 'sampler2D'} baseT, gainT;
vec3 dec(vec3 v) { return mix(pow((v + 0.055) / 1.055, vec3(2.4)), v / 12.92, vec3(lessThanEqual(v, vec3(0.04045)))); }
float enc(float c) { float a = abs(c); return sign(c) * (a <= 0.0031308 ? 12.92 * a : 1.055 * pow(a, 1.0 / 2.4) - 0.055); }
float lum(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
const float PI = 3.14159265358979;
vec3 camDir(vec2 p) {
  float m = uf.x;
  if (m > 2.5) {
    float r = length(p) / ua.w;
    if (r < 1e-6) return vec3(0.0, 0.0, -1.0);
    float th = m > 3.5 ? 2.0 * atan(r * tan(0.5 * uf.w)) : r * uf.w;
    return vec3(p / length(p) * sin(th), -cos(th));
  }
  if (m > 0.5 && m < 1.5) {
    float ax = abs(p.x), rr = ug.y, t0 = 1.0 / max(ax, 1e-6), t = t0;
    if (ax > rr) { float v = log(ax / rr); t = (exp(-v) - ug.z * pow(v, ug.w)) / rr; }
    float phi = atan(1.0, mix(t0, t, uf.y)), sc = ax > 1e-5 ? ax / max(sin(phi), 1e-6) : 1.0;
    return normalize(vec3(sign(p.x) * sin(phi), p.y / sc, -cos(phi)));
  }
  if (m > 1.5) {
    float dd = uf.y, k = p.x * p.x / ((dd + 1.0) * (dd + 1.0));
    float disc = k * k * dd * dd - (k + 1.0) * (k * dd * dd - 1.0);
    float cl = (-k * dd + sqrt(max(disc, 0.0))) / (k + 1.0), sc = (dd + 1.0) / (dd + cl);
    return normalize(vec3(p / sc, -cl));
  }
  return normalize(vec3(p, -1.0));
}
vec3 light(vec3 b, vec3 g) {
  if (uc.w > 1.5) return b;
  vec3 c = dec(b);
  if (uc.w > 0.5) {
    vec3 lg = ud.x + pow(max(g, vec3(1e-6)), vec3(ud.z)) * (ud.y - ud.x);
    c = max((c + ud.w) * exp2(lg) - ud.w, vec3(0.0)) * exp2(-ue.x);
  }
  return c;
}
${cube ? `vec3 pic(vec3 d, float lod) {
  vec3 r = ue.y > 0.5 ? vec3(d.x, d.y, -d.z) : d;
  return light(textureLod(baseT, r, lod).rgb, textureLod(gainT, r, lod).rgb);
}
vec3 around(vec3 d) {
  float lvl = max(floor(log2(float(textureSize(baseT, 0).x) / 90.0) + 0.5), 0.0), a = PI / 180.0;
  vec3 up = abs(d.y) > 0.9 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 1.0, 0.0), t1 = normalize(cross(d, up)), t2 = cross(t1, d), sum = vec3(0.0);
  for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++)
    sum += float((2 - abs(i)) * (2 - abs(j))) * pic(normalize(d + t1 * (float(i) * a) + t2 * (float(j) * a)), lvl);
  return sum / 16.0;
}` : `vec3 texel(vec2 uv, float lod) { return light(textureLod(baseT, uv, lod).rgb, textureLod(gainT, uv, lod).rgb); }
vec2 place(vec3 d) {
  float m = ug.x;
  if (m > 2.5) {
    vec3 q = vec3(d.x, d.y, -d.z); vec2 pr = vec2(0.0);
    if (m < 3.5) { float r = length(q.xy); if (r > 1e-6) pr = q.xy / r * acos(clamp(q.z, -1.0, 1.0)) / PI; }
    else pr = normalize(q + vec3(0.0, 1e-6, 1.0)).xy;
    return length(pr) <= 1.0 ? vec2(0.5 + 0.5 * pr.x, 0.5 - 0.5 * pr.y) : vec2(-1.0);
  }
  float v = m > 0.5 ? 0.5 - (d.y / max(length(d.xz), 1e-6)) / ub.w : 0.5 - asin(clamp(d.y, -1.0, 1.0)) / ub.w;
  return vec2(atan(d.x, -d.z) / ub.z + 0.5, v);
}
vec3 around(vec2 uv) {
  float span = ug.x > 1.5 && ug.x < 2.5 ? 1.6 : ub.z;
  ivec2 s0 = textureSize(baseT, 0);
  float want = max(float(s0.x) / (180.0 * max(span, 0.1) / (2.0 * PI)), 1.0);
  float lv = min(max(floor(log2(want) + 0.5), 0.0), floor(log2(float(max(s0.x, s0.y)))));
  vec2 sz = vec2(textureSize(baseT, int(lv))), p = uv * sz - 0.5, f = fract(p), i = floor(p), f2 = f * f, f3 = f2 * f;
  vec2 w0 = (1.0 - 3.0 * f + 3.0 * f2 - f3) / 6.0, w1 = (4.0 - 6.0 * f2 + 3.0 * f3) / 6.0, w2 = (1.0 + 3.0 * f + 3.0 * f2 - 3.0 * f3) / 6.0, w3 = f3 / 6.0;
  vec2 g0 = w0 + w1, g1 = w2 + w3, h0 = (i - 0.5 + w1 / g0) / sz, h1 = (i + 1.5 + w3 / g1) / sz;
  return (texel(vec2(h0.x, h0.y), lv) * g0.x + texel(vec2(h1.x, h0.y), lv) * g1.x) * g0.y
       + (texel(vec2(h0.x, h1.y), lv) * g0.x + texel(vec2(h1.x, h1.y), lv) * g1.x) * g1.y;
}`}
float tone(float x, float s) {
  float k = 0.4, xk = log2(uc.y) - 1.5 - 0.8 * s, xd = log2(0.18) - 1.5, r = max(0.02, 1.0 - 1.4 * s), q = 1.0 - 0.5 * s;
  return x - (1.0 - r) * k * log2(1.0 + exp2((x - xk) / k)) + (1.0 - q) * k * log2(1.0 + exp2((xd - x) / k));
}
vec3 fit(vec3 c, vec3 near, float s) {
  float L = lum(c);
  if (L <= 1e-8) return c;
  float x = log2(L), b0 = log2(max(lum(near) * uc.x, 1e-8)), e = x - b0, b = b0 + e * smoothstep(1.25, 3.5, abs(e));
  return c * exp2(mix(tone(x, s), tone(b, s) + (x - b), 0.85) - x);
}
void main() {
  vec2 ndc = vuv * 2.0 - 1.0, uv = vec2(0.5);
  vec3 d = vec3(0.0, 0.0, -1.0), c = vec3(0.0);
  if (ug.x > 1.5 && ug.x < 2.5) {
    uv = vec2(ua.x + ndc.x * ua.w * ub.x / ug.y, ua.y - ndc.y * ua.w);
    float lo = (uv.x - 0.5) * 2.0 * PI, la = (0.5 - uv.y) * PI;
    d = vec3(sin(lo) * cos(la), sin(la), -cos(lo) * cos(la));
  } else {
    vec2 p = vec2(ndc.x * ub.x * ua.w, ndc.y * ua.w);
    float cr = cos(ua.z), sr = sin(ua.z);
    p = vec2(p.x * cr - p.y * sr, p.x * sr + p.y * cr);
    d = camDir(vec2(p.x, p.y + uf.z));
    float cp = cos(ua.y), sp = sin(ua.y);
    d = vec3(d.x, d.y * cp - d.z * sp, d.y * sp + d.z * cp);
    float cy = cos(ua.x), sy = sin(ua.x);
    d = vec3(d.x * cy - d.z * sy, d.y, d.x * sy + d.z * cy);
    ${cube ? '' : 'uv = place(d);'}
  }
  if (all(greaterThanEqual(uv, vec2(0.0))) && all(lessThanEqual(uv, vec2(1.0)))) c = ${cube ? 'pic(d, ub.y)' : 'texel(uv, ub.y)'} * uc.x;
  if (ue.z > 0.0) c = fit(c, around(${cube ? 'd' : 'uv'}), ue.z);
  float pk = uc.y, k = uc.z, L = lum(c);
  if (L > k && pk > k && ue.z <= 0.0) { float t = (L - k) / (pk - k); c *= (k + (pk - k) * t / (1.0 + t)) / L; }
  c = clamp(c, vec3(0.0), vec3(pk));
  o = vec4(enc(c.r), enc(c.g), enc(c.b), 1.0);
}`;

  // ------------------------------------------------------------------ GPU back ends
  // Both offer: kind, hdr, note, maxTex, maxCube, async upload(cube, get, gainParams) -> handle, uploadRGBE(img) -> handle,
  // draw(items, w, h), drop(handle).   get(i) -> [base, gain | null]: the bitmaps of face i (or 0), closed here after use
  // items: [{ h: handle, u: Float32Array(28), alpha, x, w }]   (x, w: the part of the canvas, default all of it)

  async function makeWebGPU(canvas) {
    if (!navigator.gpu) return null;
    const adapter = await navigator.gpu.requestAdapter({ powerPreference: 'high-performance' }).catch(() => null);
    if (!adapter) return null;
    const device = await adapter.requestDevice({ requiredLimits: { maxTextureDimension2D: adapter.limits.maxTextureDimension2D } });
    // A canvas that has once been given to WebGPU can never be used for WebGL. So everything that may fail is tried first, with
    // a canvas of its own (Firefox 141+ has WebGPU, but no rgba16float canvas: configure() throws there)
    const conf = { device, format: 'rgba16float', colorSpace: 'srgb', toneMapping: { mode: 'extended' }, alphaMode: 'opaque' };
    const giveUp = (why) => { device.destroy(); throw new Error(why); };
    device.pushErrorScope('validation');
    try { const c = document.createElement('canvas').getContext('webgpu'); c.configure(conf); c.getCurrentTexture(); c.unconfigure(); } catch (e) { giveUp(e.message); }
    const screenMQ = matchMedia('(dynamic-range: high)');
    const mk = (code, format, blend) => {
      const module = device.createShaderModule({ code });
      return device.createRenderPipeline({ layout: 'auto', vertex: { module, entryPoint: 'vs' },
        fragment: { module, entryPoint: 'fs', targets: [{ format, blend }] } });
    };
    const BLEND = { color: { srcFactor: 'constant', dstFactor: 'one-minus-constant' }, alpha: { srcFactor: 'one', dstFactor: 'zero' } };
    const pipe2d = mk(WGSL(false), 'rgba16float', BLEND), pipeCube = mk(WGSL(true), 'rgba16float', BLEND);
    const mipPipe = mk(MIP_WGSL, 'rgba8unorm'), mipPipeF = mk(MIP_WGSL, 'rgba16float');
    const bad = await device.popErrorScope();
    if (bad) giveUp(bad.message);
    const ctx = canvas.getContext('webgpu');
    if (!ctx) { device.destroy(); return null; }
    ctx.configure(conf);
    const extended = ctx.getConfiguration?.()?.toneMapping?.mode === 'extended';
    let gainPipe = null, rgbePipe = null;
    const smp = device.createSampler({ magFilter: 'linear', minFilter: 'linear', mipmapFilter: 'linear', addressModeU: 'repeat', addressModeV: 'clamp-to-edge' });
    const smpMip = device.createSampler({ magFilter: 'linear', minFilter: 'linear' });
    const levelsOf = (n) => Math.floor(Math.log2(n)) + 1;
    const T = GPUTextureUsage;
    const view = (t, layer, level) => t.createView({ dimension: '2d', baseArrayLayer: layer, arrayLayerCount: 1, baseMipLevel: level, mipLevelCount: 1 });
    const newTex = (W, H, cube, format) => {
      if (W > device.limits.maxTextureDimension2D || H > device.limits.maxTextureDimension2D) throw new Error(`Image ${W}×${H} exceeds the GPU texture limit ${device.limits.maxTextureDimension2D}.`);
      return device.createTexture({ size: [W, H, cube ? 6 : 1], format, mipLevelCount: levelsOf(Math.max(W, H)), usage: T.TEXTURE_BINDING | T.COPY_DST | T.RENDER_ATTACHMENT });
    };
    const pass = (enc, pipe, to, entries) => {
      const p = enc.beginRenderPass({ colorAttachments: [{ view: to, loadOp: 'clear', storeOp: 'store', clearValue: [0, 0, 0, 1] }] });
      p.setPipeline(pipe); p.setBindGroup(0, device.createBindGroup({ layout: pipe.getBindGroupLayout(0), entries: entries.map((resource, binding) => ({ binding, resource })) }));
      p.draw(3); p.end();
    };
    const mips = (enc, t, layer) => {
      for (let l = 1; l < t.mipLevelCount; l++) pass(enc, t.format === 'rgba16float' ? mipPipeF : mipPipe, view(t, layer, l), [view(t, layer, l - 1), smpMip]);
    };
    const picTex = (b) => {
      const t = device.createTexture({ size: [b.width, b.height], format: 'rgba8unorm', usage: T.TEXTURE_BINDING | T.COPY_DST | T.RENDER_ATTACHMENT });
      device.queue.copyExternalImageToTexture({ source: b }, { texture: t }, [b.width, b.height]); return t;
    };
    const handle = (cube, t) => {
      const ubo = device.createBuffer({ size: 112, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
      const pipe = cube ? pipeCube : pipe2d, dim = cube ? { dimension: 'cube' } : {};
      const bind = device.createBindGroup({ layout: pipe.getBindGroupLayout(0), entries: [
        { binding: 0, resource: { buffer: ubo } }, { binding: 1, resource: t.createView(dim) },
        { binding: 2, resource: dummyTex(cube).createView(dim) }, { binding: 3, resource: smp }] });
      return { cube, bt: t, ubo, bind, pipe, w: t.width, h: t.height, linear: t.format === 'rgba16float' };
    };
    const dummy = {};
    function dummyTex(cube) {
      const key = cube ? 'c' : '2';
      if (!dummy[key]) {
        dummy[key] = device.createTexture({ size: [1, 1, cube ? 6 : 1], format: 'rgba8unorm', usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST });
        for (let i = 0; i < (cube ? 6 : 1); i++)
          device.queue.writeTexture({ texture: dummy[key], origin: [0, 0, i] }, new Uint8Array([0, 0, 0, 255]), { bytesPerRow: 4 }, [1, 1]);
      }
      return dummy[key];
    }
    let lost = false, fault = '';
    device.lost.then((i) => { lost = true; fault = 'GPU device lost: ' + i.message; });
    device.addEventListener('uncapturederror', (e) => { console.error('panoview:', e.error.message); fault = 'GPU error: ' + e.error.message; });
    return {
      kind: 'webgpu',
      get hdr() { return extended && screenMQ.matches; },
      get note() { return fault || (!extended ? 'SDR fallback (browser has no HDR canvas)' : screenMQ.matches ? 'HDR output active' : 'SDR fallback (display not in HDR mode)'); },
      get lost() { return lost; },
      maxTex: device.limits.maxTextureDimension2D, maxCube: device.limits.maxTextureDimension2D,
      async upload(cube, get, gp) {          // with a gain map: linear light (16 bit float, same memory as picture + gain map)
        let t = null, gu = null;
        if (gp) {
          gainPipe = gainPipe || mk(GAIN_WGSL, 'rgba16float');
          gu = device.createBuffer({ size: 32, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
          device.queue.writeBuffer(gu, 0, new Float32Array([...gp, 0, 0, 0]));
        }
        for (let i = 0; i < (cube ? 6 : 1); i++) {
          const [b, g] = await get(i);
          if (!t) t = newTex(b.width, b.height, cube, gp ? 'rgba16float' : 'rgba8unorm');
          const enc = device.createCommandEncoder(), tmp = [];
          if (gp) { tmp.push(picTex(b), picTex(g)); pass(enc, gainPipe, view(t, i, 0), [tmp[0].createView(), tmp[1].createView(), { buffer: gu }, smpMip]); }
          else device.queue.copyExternalImageToTexture({ source: b }, { texture: t, origin: [0, 0, i] }, [b.width, b.height]);
          mips(enc, t, i);
          device.queue.submit([enc.finish()]);
          b.close(); if (g) g.close();
          if (tmp.length) { await device.queue.onSubmittedWorkDone(); for (const x of tmp) x.destroy(); }
        }
        if (gu) gu.destroy();
        return handle(cube, t);
      },
      uploadRGBE(img) {
        const t = newTex(img.width, img.height, false, 'rgba16float');
        const raw = device.createTexture({ size: [img.width, img.height], format: 'rgba8uint', usage: T.TEXTURE_BINDING | T.COPY_DST | T.RENDER_ATTACHMENT });
        {  // clear it on the GPU first: otherwise the band uploads below make the browser clear it through one huge buffer
          const enc = device.createCommandEncoder();
          enc.beginRenderPass({ colorAttachments: [{ view: raw.createView(), loadOp: 'clear', storeOp: 'store', clearValue: [0, 0, 0, 0] }] }).end();
          device.queue.submit([enc.finish()]);
        }
        // in bands: one upload of a big picture (14000 x 7000 = 392 MB) is over the GPU's buffer limit (often 256 MB)
        const row = img.width * 4, band = Math.max(1, Math.floor((64 << 20) / row));
        for (let y = 0; y < img.height; y += band) {
          const rows = Math.min(band, img.height - y);
          device.queue.writeTexture({ texture: raw, origin: [0, y] }, img.data.subarray(y * row, (y + rows) * row), { bytesPerRow: row }, [img.width, rows]);
        }
        rgbePipe = rgbePipe || mk(RGBE_WGSL, 'rgba16float');
        const enc = device.createCommandEncoder();
        pass(enc, rgbePipe, view(t, 0, 0), [raw.createView()]); mips(enc, t, 0);
        device.queue.submit([enc.finish()]);
        device.queue.onSubmittedWorkDone().then(() => raw.destroy());
        return handle(false, t);
      },
      drop(h) { h.bt.destroy(); h.ubo.destroy(); },
      draw(items, w, h) {
        if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
        const enc = device.createCommandEncoder();
        const p = enc.beginRenderPass({ colorAttachments: [{ view: ctx.getCurrentTexture().createView(), loadOp: 'clear', storeOp: 'store', clearValue: [0, 0, 0, 1] }] });
        for (const it of items) {
          device.queue.writeBuffer(it.h.ubo, 0, it.u);
          p.setViewport(it.x || 0, 0, it.w || w, h, 0, 1);
          p.setPipeline(it.h.pipe); p.setBindGroup(0, it.h.bind);
          p.setBlendConstant([it.alpha, it.alpha, it.alpha, it.alpha]);
          p.draw(3);
        }
        p.end();
        device.queue.submit([enc.finish()]);
      },
      destroy() { try { device.destroy(); } catch (e) { /* gone */ } },
    };
  }

  function makeWebGL(canvas) {
    const gl = canvas.getContext('webgl2', { alpha: false, antialias: false, depth: false, stencil: false, premultipliedAlpha: false });
    if (!gl) return null;
    const sh = (type, src) => {
      const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error('shader: ' + gl.getShaderInfoLog(s));
      return s;
    };
    const prog = (cube) => {
      const p = gl.createProgram();
      gl.attachShader(p, sh(gl.VERTEX_SHADER, GLSL_VS)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, GLSL_FS(cube)));
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error('program: ' + gl.getProgramInfoLog(p));
      const loc = {};
      for (const n of ['ua', 'ub', 'uc', 'ud', 'ue', 'uf', 'ug', 'baseT', 'gainT']) loc[n] = gl.getUniformLocation(p, n);
      gl.useProgram(p); gl.uniform1i(loc.baseT, 0); gl.uniform1i(loc.gainT, 1);
      return { p, loc };
    };
    const P2 = prog(false), PC = prog(true);
    gl.bindVertexArray(gl.createVertexArray());
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    const aniso = gl.getExtension('EXT_texture_filter_anisotropic');
    const floats = gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float');
    const finish = (t, target, cube) => {
      gl.bindTexture(target, t);
      gl.generateMipmap(target);
      gl.texParameteri(target, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      gl.texParameteri(target, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(target, gl.TEXTURE_WRAP_S, cube ? gl.CLAMP_TO_EDGE : gl.REPEAT);
      gl.texParameteri(target, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      if (aniso) gl.texParameterf(target, aniso.TEXTURE_MAX_ANISOTROPY_EXT, 4);
    };
    const dummy = {};
    function dummyTex(cube) {
      const key = cube ? 'c' : '2';
      if (!dummy[key]) {
        const t = gl.createTexture(), px = new Uint8Array([0, 0, 0, 255]);
        if (cube) { gl.bindTexture(gl.TEXTURE_CUBE_MAP, t); for (let i = 0; i < 6; i++) gl.texImage2D(gl.TEXTURE_CUBE_MAP_POSITIVE_X + i, 0, gl.RGBA8, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, px); }
        else { gl.bindTexture(gl.TEXTURE_2D, t); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, px); }
        const target = cube ? gl.TEXTURE_CUBE_MAP : gl.TEXTURE_2D;
        gl.texParameteri(target, gl.TEXTURE_MIN_FILTER, gl.NEAREST); gl.texParameteri(target, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
        dummy[key] = t;
      }
      return dummy[key];
    }
    let lost = false;
    canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); lost = true; });
    return {
      kind: 'webgl2', hdr: false, note: 'SDR output (WebGL 2, this browser has no WebGPU)',
      get lost() { return lost || gl.isContextLost(); },
      maxTex: gl.getParameter(gl.MAX_TEXTURE_SIZE), maxCube: gl.getParameter(gl.MAX_CUBE_MAP_TEXTURE_SIZE),
      async upload(cube, get, gp) {
        const target = cube ? gl.TEXTURE_CUBE_MAP : gl.TEXTURE_2D, bt = gl.createTexture(), gt = gp ? gl.createTexture() : null;
        while (gl.getError() && !gl.isContextLost()) { /* old ones */ }
        let pad = null;
        const put = (t, i, b) => {
          const send = (x) => { gl.bindTexture(target, t); gl.texImage2D(cube ? gl.TEXTURE_CUBE_MAP_POSITIVE_X + i : target, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, x); return gl.getError(); };
          if (!pad && !send(b)) return;
          // Firefox forgets the cut when a cut-out ImageBitmap is uploaded (it sends the whole atlas, which is no cube face):
          // draw the piece first and upload that
          pad = pad || document.createElement('canvas');
          if (pad.width !== b.width || pad.height !== b.height) { pad.width = b.width; pad.height = b.height; }
          const g = pad.getContext('2d', { alpha: false }); g.drawImage(b, 0, 0, pad.width, pad.height);
          const e = send(pad);
          if (e) throw new Error(`The graphics system refused the picture (WebGL error ${e}, ${b.width} × ${b.height}).`);
        };
        let w = 0, h = 0;
        for (let i = 0; i < (cube ? 6 : 1); i++) {
          const [b, g] = await get(i); w = b.width; h = b.height;
          put(bt, i, b); b.close();
          if (g) { if (gt) put(gt, i, g); g.close(); }
        }
        finish(bt, target, cube); if (gt) finish(gt, target, cube);
        if (pad) pad.width = pad.height = 0;
        return { cube, bt, gt, w, h, linear: false };
      },
      uploadRGBE(img) {
        const W = img.width, H = img.height, max = gl.getParameter(gl.MAX_TEXTURE_SIZE);
        if (W > max || H > max) throw new Error(`Image ${W}×${H} exceeds the GPU texture limit ${max}.`);
        if (!floats) throw new Error('This graphics system cannot show .hdr files (no float textures).');
        const t = gl.createTexture(), band = Math.max(1, Math.floor((4 << 20) / W)), px = new Float32Array(W * band * 4);
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.texStorage2D(gl.TEXTURE_2D, Math.floor(Math.log2(Math.max(W, H))) + 1, gl.RGBA16F, W, H);
        for (let y = 0; y < H; y += band) {
          const rows = Math.min(band, H - y), n = rows * W * 4; let o = y * W * 4;
          for (let i = 0; i < n; i += 4, o += 4) {
            const e = img.data[o + 3], f = e ? Math.pow(2, e - 136) : 0;
            for (let c = 0; c < 3; c++) px[i + c] = e ? Math.min(65000, (img.data[o + c] + 0.5) * f) : 0;
            px[i + 3] = 1;
          }
          gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, y, W, rows, gl.RGBA, gl.FLOAT, px);
        }
        finish(t, gl.TEXTURE_2D, false);
        return { cube: false, bt: t, gt: null, w: W, h: H, linear: true };
      },
      drop(h) { gl.deleteTexture(h.bt); if (h.gt) gl.deleteTexture(h.gt); },
      draw(items, w, h) {
        if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
        gl.viewport(0, 0, w, h);
        gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT);
        gl.enable(gl.BLEND); gl.blendFunc(gl.CONSTANT_ALPHA, gl.ONE_MINUS_CONSTANT_ALPHA);
        for (const it of items) {
          const P = it.h.cube ? PC : P2, target = it.h.cube ? gl.TEXTURE_CUBE_MAP : gl.TEXTURE_2D, u = it.u;
          gl.viewport(it.x || 0, 0, it.w || w, h);
          gl.useProgram(P.p);
          gl.uniform4f(P.loc.ua, u[0], u[1], u[2], u[3]); gl.uniform4f(P.loc.ub, u[4], u[5], u[6], u[7]);
          gl.uniform4f(P.loc.uc, u[8], u[9], u[10], u[11]); gl.uniform4f(P.loc.ud, u[12], u[13], u[14], u[15]);
          gl.uniform4f(P.loc.ue, u[16], u[17], u[18], u[19]); gl.uniform4f(P.loc.uf, u[20], u[21], u[22], u[23]);
          gl.uniform4f(P.loc.ug, u[24], u[25], u[26], u[27]);
          gl.activeTexture(gl.TEXTURE0); gl.bindTexture(target, it.h.bt);
          gl.activeTexture(gl.TEXTURE1); gl.bindTexture(target, it.h.gt || dummyTex(it.h.cube));
          gl.blendColor(0, 0, 0, it.alpha);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
        }
      },
      destroy() { gl.getExtension('WEBGL_lose_context')?.loseContext(); },
    };
  }

  // ------------------------------------------------------------------ the viewer
  const DEFAULTS = { yaw: 0, pitch: 0, hfov: 90, minHfov: 30, maxHfov: 120, minPitch: -90, maxPitch: 90, maxVfov: 120,
    showZoomCtrl: true, showFullscreenCtrl: true, showOrientationCtrl: true, keyboardZoom: true, mouseZoom: true,
    draggable: true, autoRotate: 0, autoRotateInactivityDelay: -1, sceneFadeDuration: 0, ev: null, renderer: 'auto',
    friction: 0.15, cacheScenes: 4, hdrCursor: true, panel: 'auto', showDragCtrl: true, loading: true, minVfov: 5 };
  // view projections, as in /hdr/viewer.html; settings are remembered under the same names (same site)
  const PROJ = { normal: { n: 0, name: 'Normal', k: 1, shift: 0 }, panini: { n: 2, name: 'Panini', k: 0.75, shift: 0.8 },
    piranesi: { n: 1, name: 'Piranesi (exp.)', k: 0.51, shift: 0.75 },
    fisheye: { n: 3, name: 'Fisheye', k: 1, shift: 0, wide: 270, start: 180 }, planet: { n: 4, name: 'Little planet', k: 1, shift: 0, wide: 330, start: 300 } };
  const SHIFT_EDGE = Math.tan(70 * D2R);          // shift: the picture edge stays within 70 deg up / down
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* private mode */ } },
  };
  const PASS = ['yaw', 'pitch', 'hfov', 'minHfov', 'maxHfov', 'minPitch', 'maxPitch', 'ev', 'hotSpots', 'title', 'src', 'type',
    'cubeMap', 'panorama', 'haov', 'vaov', 'data'];

  function viewer(container, config) {
    addStyle();
    const root = typeof container === 'string' ? document.getElementById(container) : container;
    if (!root) throw new Error('panoview: no container ' + container);
    config = config || {};
    const glob = Object.assign({}, DEFAULTS, config.default || {}, config);
    delete glob.scenes; delete glob.default;
    const scenes = config.scenes || null;
    root.classList.add('pv-root');
    if (getComputedStyle(root).position === 'static') root.style.position = 'relative';
    if (!root.hasAttribute('tabindex')) root.tabIndex = 0;
    root.replaceChildren();
    const canvas = document.createElement('canvas'); canvas.className = 'pv-c';
    const hsLayer = document.createElement('div'); hsLayer.className = 'pv-hsl';
    const ctl = document.createElement('div'); ctl.className = 'pv-ctl';
    const load = document.createElement('div'); load.className = 'pv-load pv-gone';
    load.innerHTML = '<span>Loading…</span><i><b></b></i>';
    root.append(canvas, hsLayer, ctl, load);

    const listeners = {};
    const emit = (type, ...a) => { for (const f of (listeners[type] || []).slice()) { try { f(...a); } catch (e) { console.error(e); } } };
    const V = { yaw: 0, pitch: 0, hfov: 90, roll: 0, zoom: 1, cx: 0.5, cy: 0.5 };   // zoom (1 = fits), cx, cy: flat pictures
    let Q = full('sph');            // how the picture is read (KIND, angles covered)
    let lim = { minHfov: 30, maxHfov: 120, minPitch: -90, maxPitch: 90 };
    let gpu = null, cur = null, fade = null, sceneId = null, loaded = false, destroyed = false, loadToken = 0, curCfg = null;
    let pair = null;                // two pictures: { a, b, linked, names }; linked = side by side, else A/B (cur = the shown one)
    const cache = new Map();        // scene key -> { tex, src }
    let dirty = false, anim = null, inertia = null, spin = null, keys = new Set(), lastInput = performance.now();
    let autoSpeed = glob.autoRotate || 0, autoOn = !!autoSpeed, autoRamp = 0, autoDelay = glob.autoRotateInactivityDelay;
    let autoOwn = isNum((config.default || {}).autoRotate) || isNum(config.autoRotate);      // the page decides, not the pano.json
    let orient = null;              // { offset, q } while the motion sensor steers
    const pointers = new Map();
    let pinch = 0, lastT = 0, peak = 1, hdrOn = true;
    const P = { mode: 'normal', k: 1, shift: 0, wide: 180, back: 1,    // projection, its strength, shift 0..1, fov of fisheye / planet; back: shift to return to
      mid: store.get('hdrpano.pir.mid', 0.25), soft: store.get('hdrpano.pir.soft', 1) };       // Piranesi: normal middle, softness
    const PD = () => PROJ[P.mode];
    let fitS = isNum(glob.fit) ? clamp(glob.fit, 0, 1) : clamp((+store.get('dativ-hdr-fit', 0) || 0) / 100, 0, 1), steer = !!store.get('hdrpano.steer', false), syncPanel = () => {};

    function sceneCfg(id) {
      const s = scenes ? scenes[id] : null;
      if (scenes && !s) throw new Error('unknown scene ' + id);
      const c = Object.assign({}, glob);
      if (s) for (const k of Object.keys(s)) c[k] = s[k];
      if (!s) for (const k of PASS) if (config[k] !== undefined) c[k] = config[k];
      return c;
    }

    // ---------- view maths
    const viewW = () => canvas.clientWidth / (pair && pair.linked ? 2 : 1);              // the width one picture is shown in
    const aspect = () => Math.max(1, viewW()) / Math.max(1, canvas.clientHeight);
    const isFlat = () => Q.kind === 'flat';
    const picAspect = (src) => src.w / src.h;
    const flatHalf = () => Math.max(0.5, 0.5 * picAspect(cur.src) / aspect()) / V.zoom;   // half window height in picture heights
    const coverV = () => (Q.kind === 'cyl' ? 2 * Math.atan(Q.vspan / 2) : Q.vspan) / D2R;   // degrees covered, top to bottom
    const hfovOf = (v) => 2 * Math.atan(Math.tan(clamp(v, 1, 170) * D2R / 2) * aspect()) / D2R;
    // one screen height of dragging = so many degrees: the point under the pointer follows it (exact in the middle)
    const dragDeg = () => (PD().wide ? P.wide : 2 * tanV() / D2R);
    function move(fx, fy) {               // turn (or slide a flat picture) by parts of the screen height; right / up = positive
      if (isFlat()) { if (!cur) return; const per = 2 * flatHalf(); V.cx += fx * per / picAspect(cur.src); V.cy -= fy * per; }
      else { const d = dragDeg(); V.yaw += fx * d; V.pitch += fy * d; }
    }
    function tanV() { return PD().wide ? 1 : Math.tan(V.hfov * D2R / 2) / aspect(); }
    const vfov = () => (PD().wide ? P.wide : 2 * Math.atan(tanV()) / D2R);                  // top to bottom, degrees
    function setVfov(v) { if (PD().wide) P.wide = v; else V.hfov = hfovOf(v); }
    const zoom = (f) => { if (isFlat()) V.zoom /= f; else if (PD().wide) P.wide *= f; else V.hfov *= f; emit('zoomchange', V.hfov); };
    const shiftK = () => (PD().wide || orient || isFlat() ? 0 : P.shift);
    // the tilt, split: one part turns the camera, the other slides the upright picture plane (tan)
    const split = () => { const s = shiftK(), p = V.pitch * D2R; return [p * (1 - s), Math.tan(p * s)]; };
    let lastAspect = 0;
    function clampView() {
      if (isFlat()) { V.zoom = clamp(V.zoom, 0.05, 64); V.cx = clamp(V.cx, 0, 1); V.cy = clamp(V.cy, 0, 1); lastAspect = aspect(); return; }
      const a = aspect();
      if (glob.keepVfov && lastAspect && a !== lastAspect) V.hfov = 2 * Math.atan(Math.tan(V.hfov * D2R / 2) * a / lastAspect) / D2R;
      lastAspect = a;
      const pan = P.mode === 'panini' || P.mode === 'piranesi';
      if (PD().wide) P.wide = clamp(P.wide, 15, PD().wide);
      const hOf = (v) => 2 * Math.atan(Math.tan(v * D2R / 2) * a) / D2R;
      const maxH = Math.min(pan ? 178 : lim.maxHfov, hOf(pan ? 170 : glob.maxVfov));
      V.hfov = clamp(V.hfov, Math.min(Math.max(lim.minHfov, hOf(glob.minVfov)), maxH), maxH);
      const vHalf = vfov() / 2, probe = Q.kind === 'angular' || Q.kind === 'mirror';
      let pmin = lim.minPitch, pmax = lim.maxPitch;
      if (!probe && (Q.kind === 'cyl' || Q.vspan < Math.PI - 1e-3)) { const m = Math.max(0, coverV() / 2 - vHalf); pmax = Math.min(pmax, m); pmin = Math.max(pmin, -m); }
      if (shiftK() > 0) { const m = Math.atan(Math.max(0, SHIFT_EDGE - tanV())) / shiftK() / D2R; pmin = Math.max(pmin, -m); pmax = Math.min(pmax, m); }
      V.pitch = pmin > pmax ? 0 : clamp(V.pitch, pmin, pmax);
      if (Q.hspan < 2 * Math.PI - 1e-3) { const m = Math.max(0, Q.hspan / D2R / 2 - V.hfov / 2); V.yaw = clamp(V.yaw, -m, m); }
      else V.yaw = wrap180(V.yaw);
    }
    // Piranesi: normal for |x| < middle * half width, 90 deg sideways at 1.15 half widths; exponent of the squeeze from 'soft'
    function pirParams(half) {
      const mid = clamp(P.mid, 0.02, 1), n = 1 + 5 * P.soft, v90 = Math.log(1.15 / mid);
      return [mid * half, Math.exp(-v90) / Math.pow(v90, n), n];
    }
    function pirAngle(ax, half) {            // horizontal angle shown at the distance ax from the middle (as in the shaders)
      const [rr, w, n] = pirParams(half), t0 = 1 / Math.max(ax, 1e-6); let t = t0;
      if (ax > rr) { const v = Math.log(ax / rr); t = (Math.exp(-v) - w * Math.pow(v, n)) / rr; }
      return Math.atan2(1, t0 + (t - t0) * P.k);
    }
    const peakNow = (src) => (hdrOn || !src.hdr ? peak : 1);
    const gainFit = (src) => (src.hdr ? fitS : 0);
    function uniforms(src, view, tex, w, h) {
      const pj = view.proj || { ...P, shift: shiftK() }, q = view.pic || Q, pd = PROJ[pj.mode], half = pj.wide * D2R / 2, flat = q.kind === 'flat';
      const t = pd.wide ? 1 : Math.tan(view.hfov * D2R / 2) / aspect(), fh = flat ? view.half || flatHalf() : 0;
      const T = Math.tan(half / 2);       // little planet: taken between the dense middle and the stretched rim
      const radPx = !pd.wide ? 2 * t / h : pj.mode === 'fisheye' ? 2 * half / h : (2 / h) * 2 * T / (1 + 0.25 * T * T);
      const fitNow = gainFit(src);
      const texels = flat ? 2 * fh / h * (tex.cube ? Math.PI * tex.w / 2 : tex.h) : radPx / (tex.cube ? 2 / tex.w : q.hspan / tex.w);   // per screen pixel
      const lod = Math.max(0, Math.log2(Math.max(texels, 1e-6)));
      const gp = src.gainParams;
      const ev = isNum(glob.ev) ? glob.ev : src.ev;
      const top = peakNow(src), pk = fitNow > 0 ? Math.pow(top, 1 - fitNow) * (top > 1 ? Math.pow(2, fitNow) : 1) : top;
      const knee = src.hdr ? pk * 0.5 : pk, pp = pirParams(t * w / h);
      return new Float32Array([flat ? view.cx : view.yaw * D2R, flat ? view.cy : view.pitch * D2R * (1 - pj.shift), view.roll * D2R, flat ? fh : t,
        w / h, lod, q.hspan, q.vspan,
        Math.pow(2, ev), pk, knee, tex.linear ? 2 : gp ? 1 : 0,
        gp ? gp[0] : 0, gp ? gp[1] : 0, gp ? gp[2] : 1, gp ? gp[3] : 0,
        gp ? gp[4] : 0, src.flipZ ? 1 : 0, fitNow, 0,
        pd.n, pj.k, Math.tan(view.pitch * D2R * pj.shift), half,
        KIND[q.kind], flat ? picAspect(src) : pp[0], pp[1], pp[2]]);
    }
    // world direction <-> screen: same rotations as the shaders (roll, then pitch, then yaw)
    function dirToScreen(yawDeg, pitchDeg, w, h) {
      if (isFlat()) {                                         // a full sphere, unrolled
        const half = flatHalf();
        return [((yawDeg / 360 + 0.5 - V.cx) * picAspect(cur.src) / (half * w / h) * 0.5 + 0.5) * w, ((0.5 - pitchDeg / 180 - V.cy) / half * 0.5 + 0.5) * h];
      }
      const y = yawDeg * D2R, p = pitchDeg * D2R;
      let x = Math.cos(p) * Math.sin(y), yy = Math.sin(p), z = -Math.cos(p) * Math.cos(y);
      const cy = Math.cos(V.yaw * D2R), sy = Math.sin(V.yaw * D2R);
      [x, z] = [x * cy + z * sy, -x * sy + z * cy];
      const [tilt, slide] = split(), cp = Math.cos(tilt), sp = Math.sin(tilt);
      [yy, z] = [yy * cp + z * sp, -yy * sp + z * cp];
      const t = tanV(), a = w / h;
      if (PD().wide) {                                        // fisheye / little planet: distance from the middle ~ angle
        const th = Math.acos(clamp(-z, -1, 1)), half = P.wide * D2R / 2, n = Math.hypot(x, yy) || 1;
        const r = P.mode === 'planet' ? Math.tan(Math.min(th, 3.1) / 2) / Math.tan(half / 2) : th / half;
        x *= r / n; yy *= r / n;
      } else if (P.mode === 'panini') {
        const c = Math.hypot(x, z), s = c > 1e-6 ? (P.k + 1) / (P.k + -z / c) : 0;
        if (P.k + -z / c < 0.05 || c <= 1e-6) return null;
        x = s * x / c; yy = s * yy / c;
      } else if (P.mode === 'piranesi') {
        const c = Math.hypot(x, z), phi = Math.abs(Math.atan2(x, -z)), edge = t * a;
        if (c <= 1e-6 || phi > pirAngle(1.3 * edge, edge)) return null;
        let lo = 0, hi = 1.3 * edge;                          // no closed form: where is this angle drawn?
        for (let i = 0; i < 40; i++) { const m = (lo + hi) / 2; if (pirAngle(m, edge) < phi) lo = m; else hi = m; }
        const sc = phi > 1e-5 ? lo / Math.sin(phi) : 1;
        x = Math.sign(x) * lo; yy = sc * yy / c;
      } else { if (z > -1e-3) return null; x /= -z; yy /= -z; }
      yy -= slide;
      const cr = Math.cos(-V.roll * D2R), sr = Math.sin(-V.roll * D2R);
      [x, yy] = [x * cr - yy * sr, x * sr + yy * cr];
      return [(x / (t * a) * 0.5 + 0.5) * w, (0.5 - yy / t * 0.5) * h];
    }
    function screenToDir(px, py) {
      const w = viewW(), h = canvas.clientHeight, t = tanV();
      if (pair && pair.linked) px %= w;
      if (isFlat()) {
        const half = flatHalf(), u = V.cx + (px / w * 2 - 1) * half * (w / h) / picAspect(cur.src), v = V.cy - (1 - py / h * 2) * half;
        return [(0.5 - v) * 180, (u - 0.5) * 360];
      }
      let x = (px / w * 2 - 1) * (w / h) * t, y = (1 - py / h * 2) * t;
      const cr = Math.cos(V.roll * D2R), sr = Math.sin(V.roll * D2R);
      [x, y] = [x * cr - y * sr, x * sr + y * cr];
      const [tilt, slide] = split(); y += slide;
      let d = [x, y, -1];
      if (PD().wide) {
        const r = Math.hypot(x, y), half = P.wide * D2R / 2, th = P.mode === 'planet' ? 2 * Math.atan(r * Math.tan(half / 2)) : r * half;
        d = r < 1e-6 ? [0, 0, -1] : [x / r * Math.sin(th), y / r * Math.sin(th), -Math.cos(th)];
      } else if (P.mode === 'panini') {
        const q = P.k, k = x * x / ((q + 1) * (q + 1)), c = (-k * q + Math.sqrt(Math.max(0, k * k * q * q - (k + 1) * (k * q * q - 1)))) / (k + 1), s = (q + 1) / (q + c);
        d = [x / s, y / s, -c];
      } else if (P.mode === 'piranesi') {
        const ax = Math.abs(x), phi = pirAngle(ax, t * w / h), sc = ax > 1e-5 ? ax / Math.max(Math.sin(phi), 1e-6) : 1;
        d = [Math.sign(x) * Math.sin(phi), y / sc, -Math.cos(phi)];
      }
      const n = Math.hypot(d[0], d[1], d[2]); d = d.map((v) => v / n);
      const cp = Math.cos(tilt), sp = Math.sin(tilt);
      d = [d[0], d[1] * cp - d[2] * sp, d[1] * sp + d[2] * cp];
      const cy = Math.cos(V.yaw * D2R), sy = Math.sin(V.yaw * D2R);
      d = [d[0] * cy - d[2] * sy, d[1], d[0] * sy + d[2] * cy];
      return [Math.asin(clamp(d[1], -1, 1)) / D2R, Math.atan2(d[0], -d[2]) / D2R];
    }

    // ---------- drawing
    function redraw() { if (!dirty && !destroyed) { dirty = true; requestAnimationFrame(frame); } }
    function frame(now) {
      dirty = false;
      if (destroyed) return;
      const dt = Math.min(0.1, lastT ? (now - lastT) / 1000 : 0); lastT = now;
      let moving = step(now, dt);
      clampView();
      if (gpu && cur) {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const w = clamp(Math.round(canvas.clientWidth * dpr), 1, 8192), h = clamp(Math.round(canvas.clientHeight * dpr), 1, 8192);
        const own = (e) => (pair && pair.linked && !isFlat() && e.src.pic.kind !== 'flat' ? { ...V, pic: e.src.pic } : V);    // side by side: each its own type
        const item = (e, x, pw) => ({ h: e.tex, u: uniforms(e.src, own(e), e.tex, pw, h), alpha: 1, x, w: pw });
        const items = !(pair && pair.linked) || w < 8 ? [item(cur, 0, w)]        // side by side: a 2 px black gap between them
          : [item(pair.a, 0, Math.floor(w / 2) - 1), item(pair.b, Math.ceil(w / 2) + 1, w - Math.ceil(w / 2) - 1)];
        if (fade) {
          const k = clamp((now - fade.t0) / fade.ms, 0, 1);
          if (k >= 1) { release(fade.entry); fade = null; }
          else { items.push({ h: fade.entry.tex, u: uniforms(fade.entry.src, fade.view, fade.entry.tex, w, h), alpha: 1 - k * k * (3 - 2 * k) }); moving = true; }
        }
        gpu.draw(items, w, h);
        placeHotspots();
      } else if (gpu) gpu.draw([], canvas.width, canvas.height);
      syncPanel();
      if (moving) redraw(); else { lastT = 0; wakeLater(); }
    }
    let wake = 0;                   // nothing moves, nothing is drawn: a timer starts the auto rotation again
    function wakeLater() {
      clearTimeout(wake);
      if (!autoOn && autoSpeed && autoDelay >= 0 && loaded && !destroyed && !isFlat())
        wake = setTimeout(redraw, Math.max(250, autoDelay - (performance.now() - lastInput) + 30));
    }
    // per-frame motion: animation, inertia, right-button spin, keys, auto rotation, motion sensor. Returns: keep going
    function step(now, dt) {
      let go = false;
      if (anim) {
        const k = clamp((now - anim.t0) / anim.ms, 0, 1), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        V.yaw = anim.y0 + anim.dy * e; V.pitch = anim.p0 + (anim.p1 - anim.p0) * e; V.hfov = anim.h0 + (anim.h1 - anim.h0) * e;
        if (k >= 1) { const cb = anim.cb; anim = null; emit('animatefinished', { pitch: V.pitch, yaw: V.yaw, hfov: V.hfov }); cb && cb(); }
        else go = true;
        emit('viewchange');
      }
      if (inertia) {
        const f = Math.pow(1 - clamp(glob.friction, 0.01, 1), dt * 60);    // as Pannellum: speed x (1 - friction) per 1/60 s
        move(inertia.vx * dt, inertia.vy * dt);
        inertia.vx *= f; inertia.vy *= f;
        if (Math.hypot(inertia.vx, inertia.vy) < 0.008) inertia = null; else go = true;
        emit('viewchange');
      }
      if (spin) {
        const h = canvas.clientHeight || 1, dead = 0.01;
        const off = (v) => (Math.abs(v) < dead ? 0 : v - Math.sign(v) * dead);
        const want = spin.held ? [off((spin.x - spin.x0) / h), off((spin.y - spin.y0) / h)] : [0, 0];
        const k = 1 - Math.exp(-dt / (spin.held ? 0.08 : 0.25));
        spin.vx += (want[0] - spin.vx) * k; spin.vy += (want[1] - spin.vy) * k;
        const rate = 3 * dt;               // half a screen off centre: 1.5 screen heights per second
        move(spin.vx * rate, -spin.vy * rate);
        if (!spin.held && Math.hypot(spin.vx, spin.vy) < 1e-4) spin = null; else go = true;
        emit('viewchange');
      }
      if (keys.size) {
        const r = 60 * dt * V.hfov / 90;
        const kx = (keys.has('right') ? 1 : 0) - (keys.has('left') ? 1 : 0), ky = (keys.has('up') ? 1 : 0) - (keys.has('down') ? 1 : 0);
        if (isFlat()) move(kx * 0.6 * dt, ky * 0.6 * dt); else { V.yaw += kx * r; V.pitch += ky * r; }
        if (keys.has('in')) zoom(Math.exp(-dt * 0.9));
        if (keys.has('out')) zoom(Math.exp(dt * 0.9));
        go = true; lastInput = now; emit('viewchange');
      }
      if (orient && orient.q && !isFlat()) { applyOrientation(); go = true; }
      const idle = !anim && !inertia && !spin && !keys.size && !pointers.size && !orient;
      if (!autoOn && autoSpeed && autoDelay >= 0 && idle && loaded && now - lastInput > autoDelay) autoOn = true;
      if (autoOn && autoSpeed && idle && loaded && !isFlat()) {
        autoRamp = Math.min(1, autoRamp + dt / 1.5);
        V.yaw -= autoSpeed * dt * autoRamp * autoRamp;
        if (isNum(glob.autoRotatePitch)) V.pitch += (glob.autoRotatePitch - V.pitch) * Math.min(1, dt * 2);
        go = true; emit('viewchange');
      } else autoRamp = 0;
      return go;
    }
    function userInput() {
      lastInput = performance.now(); anim = null;
      autoStop();
    }
    let touched = false;            // the visitor has taken over: no scene starts the auto rotation again (only autoRotateInactivityDelay does)
    function autoStop() { touched = true; lastInput = performance.now(); autoOn = false; autoRamp = 0; }
    // everything counts: picture, hot spots, buttons, panel (capture: also where the event is stopped on its way)
    for (const t of ['pointerdown', 'click', 'wheel', 'input']) root.addEventListener(t, autoStop, { capture: true, passive: true });

    // ---------- hot spots
    let spots = [];
    function buildHotspots(list) {
      hsLayer.replaceChildren(); spots = [];
      for (const hs of list || []) {
        const el = document.createElement('div');
        el.className = 'pv-hs' + (hs.type === 'info' ? ' pv-info' : '') + (hs.cssClass ? ' ' + hs.cssClass : '');
        el.tabIndex = 0;
        if (hs.text) { const tip = document.createElement('span'); tip.className = 'pv-tip'; tip.textContent = hs.text; el.append(tip); el.setAttribute('aria-label', hs.text); }
        const act = (e) => {
          e.preventDefault(); e.stopPropagation();
          if (hs.clickHandlerFunc) hs.clickHandlerFunc(e, hs.clickHandlerArgs);
          else if (hs.type === 'scene' && hs.sceneId) loadScene(hs.sceneId, hs.targetPitch, hs.targetYaw, hs.targetHfov);
          else if (hs.URL) window.open(hs.URL, hs.attributes?.target || '_blank', 'noopener');
        };
        el.addEventListener('click', act);
        el.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') act(e); });
        el.addEventListener('pointerdown', (e) => e.stopPropagation());
        hsLayer.append(el);
        spots.push({ hs, el });
      }
    }
    function placeHotspots() {
      if (!spots.length) return;
      const w = canvas.clientWidth, h = canvas.clientHeight;
      for (const s of spots) {
        const p = dirToScreen(s.hs.yaw || 0, s.hs.pitch || 0, w, h);
        if (!p || p[0] < -40 || p[1] < -40 || p[0] > w + 40 || p[1] > h + 40) { s.el.style.display = 'none'; continue; }
        s.el.style.display = '';
        s.el.style.transform = `translate(${p[0].toFixed(1)}px,${p[1].toFixed(1)}px)`;
      }
    }

    // ---------- loading scenes
    function progress(f) {
      const b = load.querySelector('b');
      if (f === null || !glob.loading) { load.classList.add('pv-gone'); return; }
      load.classList.remove('pv-gone'); b.style.width = Math.round(f * 100) + '%';
    }
    function showError(msg) {
      progress(null);
      if (!glob.loading) { emit('error', msg); return; }      // the page shows it itself
      let e = root.querySelector('.pv-err');
      if (!e) { e = document.createElement('div'); e.className = 'pv-err'; root.append(e); }
      e.textContent = msg;
      emit('error', msg);
    }
    const loadPeak = () => { const v = store.get('hdrpano.peak', 12); return isNum(v) && v >= 1 ? v : 12; };
    async function ensureGPU() {
      if (gpu) return gpu;
      const want = glob.renderer;
      if (want !== 'webgl') gpu = await makeWebGPU(canvas).catch((e) => { console.warn('panoview: WebGPU failed', e); return null; });
      if (!gpu && want !== 'webgpu') gpu = makeWebGL(canvas);
      if (!gpu) throw new Error('This browser can show no 3D graphics (neither WebGPU nor WebGL 2).');
      peak = gpu.hdr ? loadPeak() : 1;
      return gpu;
    }
    const tick = () => new Promise((r) => setTimeout(r, 30));
    async function fetchTextures(src, onProg) {
      const files = src.files.concat(src.gain || []), sizes = (src.meta && src.meta.sizes) || {};
      const got = files.map((u, i) => [0, (src.gain ? [sizes.base, sizes.gain][i] : files.length === 1 ? sizes.base : 0) || 0]);
      const blobs = await Promise.all(files.map((u, i) => fetchBlob(u, (a, t) => {
        got[i] = [a, t || got[i][1]]; const T = got.reduce((s, g) => s + (g[1] || 4e5), 0), A = got.reduce((s, g) => s + g[0], 0);
        onProg(Math.min(0.97, A / T), A, got.every((g) => g[1]) ? T : 0);
      })));
      if (!glob.loading) { emit('prepare', src.title || ''); await tick(); }
      const t0 = performance.now(), done = (tex, w, h) => {
        src.w = src.w || w; src.h = src.h || h;
        if (!src.pic) src.pic = full(isDouble(src.w, src.h) ? 'sph' : 'flat');
        src.bytes = blobs.reduce((s, b) => s + b.size, 0); src.ms = performance.now() - t0;
        return tex;
      };
      if (src.kind === 'rgbe') {
        const img = decodeRGBE(await blobs[0].arrayBuffer()), st = rgbeStats(img);
        src.ev = Math.round(st.autoEV * 10) / 10; src.max = st.max;
        return done(gpu.uploadRGBE(img), img.width, img.height);
      }
      const baseBlobs = blobs.slice(0, src.files.length), gainBlob = src.gain ? blobs[src.files.length] : null;
      const capCube = Math.min(gpu.maxCube, COARSE ? 2048 : 1e9), capTex = Math.min(gpu.maxTex, COARSE ? 8192 : 1e9);
      if (src.kind === 'cube' && src.atlas) {            // one atlas: 3 x 2 cells (+X -X +Y / -Y +Z -Z), face + pad around
        const { face, pad = 0 } = src.atlas, cell = face + 2 * pad;
        const at = await Promise.all([baseBlobs[0], gainBlob].map((b) => b && createImageBitmap(b, BMP_OPT)));
        const cut = (a, i) => a && bitmap(a, capCube, [(i % 3) * cell + pad, Math.floor(i / 3) * cell + pad, face, face]);
        const tex = await gpu.upload(true, (i) => Promise.all([cut(at[0], i), cut(at[1], i)]), src.gainParams);
        for (const a of at) if (a) a.close();
        return done(tex, 4 * face, 2 * face);
      }
      if (src.kind === 'cube') {                         // six faces, Pannellum order -> cube layers
        const faces = await Promise.all(baseBlobs.map((b) => bitmap(b, capCube)));
        const F = Math.min(...faces.map((f) => f.width));
        const same = await Promise.all(faces.map((f) => (f.width === F && f.height === F ? f : bitmap(f, F, [0, 0, f.width, f.height]).then((n) => { f.close(); return n; }))));
        return done(await gpu.upload(true, (i) => [same[P_LAYER[i]], null], null), 4 * F, 2 * F);
      }
      const one = await Promise.all([baseBlobs[0], gainBlob].map((b) => b && bitmap(b, capTex))), w = one[0].width, h = one[0].height;
      return done(await gpu.upload(false, () => one, src.gainParams), w, h);
    }
    function release(entry) {
      if (!entry || entry === cur || (pair && (entry === pair.a || entry === pair.b)) || (fade && fade.entry === entry)) return;
      if (![...cache.values()].includes(entry) && gpu) gpu.drop(entry.tex);
    }
    function trimCache() {           // oldest first; the shown picture and the one fading out stay
      for (const [k, e] of [...cache.entries()]) {
        if (cache.size <= Math.max(1, glob.cacheScenes)) break;
        if (e === cur || (fade && fade.entry === e) || (pair && (pair.a === e || pair.b === e))) continue;
        cache.delete(k); if (gpu) gpu.drop(e.tex);
      }
    }
    let startView = null;
    function setMode(m) {
      P.mode = PROJ[m] ? m : 'normal'; const d = PD();
      P.k = clamp(+store.get('hdrpano.k.' + P.mode, d.k), 0, 1); P.shift = clamp(+store.get('hdrpano.shift.' + P.mode, d.shift), 0, 1);
      P.back = P.shift || d.shift || 1;
      if (d.wide) P.wide = d.start;
      if (P.mode === 'planet') V.pitch = -89;
    }
    function startProj(st) {             // as stored in the package's start view, else normal without shift
      P.mode = st.persp && PROJ[st.persp] ? st.persp : 'normal';
      const kept = clamp(+store.get('hdrpano.shift.' + P.mode, PD().shift), 0, 1);
      P.k = isNum(st.strength) ? clamp(st.strength, 0, 1) : PD().k; P.shift = isNum(st.shift) ? clamp(st.shift, 0, 1) : glob.rememberShift ? kept : 0;
      P.back = P.shift || kept || 1;
      if (P.mode === 'piranesi') { if (isNum(st.middle)) P.mid = clamp(st.middle, 0, 1); if (isNum(st.soft)) P.soft = clamp(st.soft, 0, 1); }
      if (PD().wide) P.wide = +st.vfov || PD().start;
      V.zoom = st.zoom || 1; V.cx = isNum(st.cx) ? st.cx : 0.5; V.cy = isNum(st.cy) ? st.cy : 0.5;
    }
    // how the picture is read: its own type first; light probes are square pictures (or anything, for files of one's own)
    function pictureTypes() {
      if (!cur || (pair && pair.linked)) return [];
      if (cur.tex.cube) return ['sph', 'flat'];
      const own = cur.src.pic.kind, probe = glob.openFiles || Math.abs(picAspect(cur.src) - 1) < 0.35;
      return [...new Set([own, ...(isDouble(cur.src.w, cur.src.h) ? ['sph'] : []), ...(probe ? ['mirror', 'angular'] : []), 'flat'])];
    }
    const defaultVfov = () => clamp(Math.min(glob.vfov || 90, coverV()), 15, 120);
    function setPicture(kind) {
      if (!cur || !KIND_NAMES[kind]) return;
      if (orient) stopOrientation();
      Q = kind === cur.src.pic.kind ? { ...cur.src.pic } : full(kind);
      V.yaw = 0; V.pitch = 0; V.zoom = 1; V.cx = V.cy = 0.5; anim = null; inertia = null;
      if (!PD().wide && !isFlat()) setVfov(defaultVfov());
      redraw();
    }
    const sceneKey = (sc) => sc.src || (sc.cubeMap ? sc.cubeMap.join('|') : sc.panorama);

    async function makeEntry(sc, alive) {          // null: something else was opened meanwhile
      const src = await resolveSource(sc, glob.checkUrl);
      if (!alive()) return null;
      const tex = await fetchTextures(src, (f, a, t) => { if (alive()) { progress(f); emit('progress', a, t); } });
      if (!alive()) { gpu.drop(tex); return null; }
      return { src, tex };
    }
    // put a picture on the screen. own: settings that win over the pano.json (a tour's scene, the page); two: second picture
    function present(entry, id, sc, own, target, two) {
      const prev = cur, before = pair;
      const fadeMs = isNum(sc.sceneFadeDuration) ? sc.sceneFadeDuration : glob.sceneFadeDuration;
      const old = prev && { ...V, proj: { ...P, shift: shiftK() }, pic: Q, half: isFlat() ? flatHalf() : 0 };
      pair = two || null;
      if (prev && fadeMs > 0 && prev !== entry && !before && !two) { const f = fade; fade = { entry: prev, view: old, t0: performance.now(), ms: fadeMs }; if (f) release(f.entry); }
      cur = entry; sceneId = id; curCfg = sc; trimCache();
      if (before) { release(before.a); release(before.b); } else if (prev !== entry) release(prev);
      // limits and start view: scene config (opened files: none), then the pano.json, then the defaults
      const s = entry.src, st = s.start || {};
      const pick = (...v) => v.find((x) => x !== undefined && x !== null && x !== '' && Number.isFinite(+x));
      Q = { ...s.pic }; lastAspect = 0;
      lim = { minHfov: +pick(scenes && scenes[id] && scenes[id].minHfov, config.minHfov, s.minHfov, glob.minHfov),
        maxHfov: Math.min(+pick(scenes && scenes[id] && scenes[id].maxHfov, config.maxHfov, s.maxHfov, glob.maxHfov), 178),
        minPitch: +pick(sc.minPitch, -90), maxPitch: +pick(sc.maxPitch, 90) };
      const startH = st.vfov ? 2 * Math.atan(Math.tan(Math.min(st.vfov, 170) * D2R / 2) * aspect()) / D2R : null;
      const yaw0 = +pick(own && own.yaw, st.yaw, glob.yaw, 0), pitch0 = +pick(own && own.pitch, st.pitch, glob.pitch, 0);
      const hfov0 = +pick(own && own.hfov, startH, glob.vfov ? hfovOf(defaultVfov()) : null, glob.hfov, 90);
      const t = target || {};
      startView = { yaw: yaw0, pitch: pitch0, hfov: hfov0, st };
      if (t.yaw === undefined || t.yaw === null) { glob.ev = own ? (isNum(config.ev) ? config.ev : null) : null; startProj(st); }       // a fresh start, not a step in a tour
      V.yaw = t.yaw === 'same' || t.yaw === 'sameAzimuth' ? V.yaw : isNum(+t.yaw) && t.yaw !== null && t.yaw !== undefined ? +t.yaw : yaw0;
      V.pitch = t.pitch === 'same' ? V.pitch : isNum(+t.pitch) && t.pitch !== null && t.pitch !== undefined ? +t.pitch : pitch0;
      V.hfov = t.hfov === 'same' ? V.hfov : isNum(+t.hfov) && t.hfov !== null && t.hfov !== undefined ? +t.hfov : hfov0;
      if (two) glob.ev = own && isNum(config.ev) ? config.ev : two.linked || s.preset ? s.ev : two.a.src.ev;    // both with the same exposure
      anim = null; inertia = null;
      clampView();
      buildHotspots(sc.hotSpots); showNames();
      if (dropEl) dropEl.hidden = true;
      progress(null); panelForScene();
      const err = root.querySelector('.pv-err'); if (err) err.remove();
      if (!autoOwn) {                                // the picture's own wish (pano.json); only all around, not next to another one
        const m = s.meta || {}, a = !two && s.pic.kind !== 'flat' && s.pic.hspan > 6.28 && isNum(m.autoRotate) ? clamp(m.autoRotate, -30, 30) : 0;
        if (!loaded || a !== autoSpeed) { autoSpeed = a; autoOn = !!a && !touched; autoRamp = 0; }
        autoDelay = isNum(m.autoRotateInactivityDelay) ? m.autoRotateInactivityDelay : glob.autoRotateInactivityDelay;
      }
      if (!loaded && autoSpeed && !touched) autoOn = true;       // auto rotation starts with the first picture (as Pannellum)
      loaded = true;
      redraw();
      emit('load', id);
    }
    async function show(id, target) {
      const token = ++loadToken, alive = () => token === loadToken && !destroyed;
      try {
        const sc = sceneCfg(id);
        await ensureGPU();
        if (!alive()) return;
        if (!sc.src && !sc.data && !sc.panorama && !sc.cubeMap && glob.openFiles) { emptyScreen(); return; }
        const key = sc.data ? null : sceneKey(sc);
        let entry = key && cache.get(key);
        if (!entry) { progress(0); entry = await makeEntry(sc, alive); if (!entry) return; } else cache.delete(key);
        if (key) cache.set(key, entry);
        let two = null;
        if (glob.src2 && !scenes) {
          const b = await makeEntry({ src: glob.src2 }, alive); if (!b) return;
          two = { a: entry, b, linked: true, names: [entry.src.title, b.src.title] };
        } else if (glob.compare && entry.src.reference) {
          const a = await makeEntry({ src: entry.src.reference, title: `${entry.src.title} (reference)` }, alive); if (!a) return;
          two = { a, b: entry, linked: false };
        }
        present(entry, id, sc, scenes ? scenes[id] || {} : config, target, two);
      } catch (e) {
        if (!alive()) return;
        console.error(e);
        showError(e.message || String(e));
      }
    }

    // ---------- two pictures, messages, opening files
    const mkEl = (cls) => { const e = document.createElement('div'); e.className = cls; e.hidden = true; root.append(e); return e; };
    const abEl = mkEl('pv-ab'), sideEl = [mkEl('pv-side'), mkEl('pv-side')], toastEl = mkEl('pv-toast');
    abEl.style.left = '50%'; sideEl[0].style.left = '25%'; sideEl[1].style.left = '75%'; toastEl.setAttribute('role', 'alert');
    function showNames() {
      const ab = pair && !pair.linked;
      abEl.hidden = !ab; if (ab) abEl.textContent = cur === pair.a ? 'A · Original (.hdr)' : 'B · Web (gain map)';
      sideEl.forEach((e, i) => { e.hidden = !(pair && pair.linked); if (!e.hidden) e.textContent = pair.names[i] || ''; });
    }
    function toggleAB() { if (pair && !pair.linked) { cur = cur === pair.a ? pair.b : pair.a; showNames(); redraw(); } }
    let toastTimer = 0;
    function toast(msg, ms) {              // a message that cannot be missed (the panel may be collapsed)
      clearTimeout(toastTimer); toastEl.hidden = !msg; toastEl.textContent = msg || '';
      if (msg) toastTimer = setTimeout(() => { toastEl.hidden = true; }, ms || 9000);
    }
    const dropEl = glob.openFiles ? mkEl('pv-drop') : null;
    if (dropEl) dropEl.innerHTML = glob.dropText || '<b>Drop a panorama here</b>';
    function emptyScreen() { if (dropEl) dropEl.hidden = false; if (panel && !panelSet && glob.panel !== 'closed') setPanel(true); emit('empty'); redraw(); }
    // the files of a package, a .hdr, an ordinary picture - or a .hdr together with a package: A/B comparison
    async function openFiles(files) {
      toast('');
      const token = ++loadToken, alive = () => token === loadToken && !destroyed;
      try {
        await ensureGPU();
        files = [...files];
        const low = (f) => f.name.toLowerCase(), byName = new Map(files.map((f) => [low(f), f]));
        const json = files.find((f) => low(f).endsWith('.json')), hdrs = files.filter((f) => HDR_EXT.test(f.name));
        let a = null, b = null;
        if (json) {
          const m = JSON.parse(await json.text()), base = byName.get((m.base || 'base.webp').toLowerCase()), gain = m.gain ? byName.get(m.gain.toLowerCase()) : null;
          if (m.format !== 'hdrpano-gainmap') throw new Error('pano.json: unknown format ' + m.format);
          if (!base || (m.gain && !gain)) throw new Error(`package incomplete: need ${m.base || 'base.webp'}${m.gain ? ' and ' + m.gain : ''} next to pano.json`);
          b = { data: { meta: m, base, gain } };
          const ref = m.reference && byName.get(m.reference.toLowerCase());
          if (ref) a = { data: { hdr: ref, name: `${m.title} (reference)` } };
        }
        const own = hdrs.filter((f) => !a || f !== a.data.hdr).pop();
        if (own) a = { data: { hdr: own, name: own.name } };
        const img = !json && !hdrs.length && files.find((f) => IMG_EXT.test(f.name));
        if (img) b = { data: { image: img, name: img.name } };
        if (!a && !b) {
          if (files.some((f) => /\.(exr|tiff?)$/i.test(f.name))) throw new Error('.exr and .tif files cannot be shown in the browser directly. Open them with HDRPano-View.exe '
            + '(it converts them on the fly), or convert them with the converter first.');
          throw new Error('nothing to show – drop a .hdr file, a picture or a package folder (pano.json + base.webp + gain.webp)');
        }
        // the new picture replaces what is shown; free its memory first (a big .hdr needs about 1 GB on the graphics card)
        const gone = [cur, pair && pair.a, pair && pair.b, fade && fade.entry];
        cur = null; pair = null; fade = null; showNames(); buildHotspots([]);
        if (!scenes) cache.clear();
        for (const e of new Set(gone)) release(e);
        redraw(); progress(0);
        const A = a && await makeEntry(a, alive); if (a && !A) return;
        const B = b && await makeEntry(b, alive); if (b && !B) { gpu.drop(A.tex); return; }
        const sc = Object.assign({}, glob, { title: (B || A).src.title, hotSpots: [], sceneFadeDuration: 0, opened: true });
        present(B || A, sceneId, sc, null, null, A && B ? { a: A, b: B, linked: false } : null);
      } catch (e) {
        if (!alive()) return;
        progress(null); console.error(e); toast(e.message || String(e));
        if (!cur) emptyScreen();
      }
    }
    // A dropped folder may hold more than one package (e.g. the converter's "before-nadir" backup inside a package):
    // only the files next to the topmost pano.json count, otherwise the pieces of two packages get mixed up.
    function pickDropped(list) {
      const depth = (d) => d.split('/').length, pkgs = list.filter((x) => x.file.name.toLowerCase() === 'pano.json');
      if (!pkgs.length) return list.filter((x) => depth(x.dir) <= 2).map((x) => x.file);          // loose files (+ one folder level)
      const top = pkgs.reduce((a, b) => (depth(b.dir) < depth(a.dir) ? b : a)).dir;
      return list.filter((x) => x.dir === top).map((x) => x.file);
    }
    async function filesFromDrop(entries) {
      const out = [];
      const walk = async (entry, dir) => {
        if (entry.isFile) { out.push({ file: await new Promise((res, rej) => entry.file(res, rej)), dir }); return; }
        const reader = entry.createReader();
        for (;;) {
          const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
          if (!batch.length) break;
          for (const e of batch) await walk(e, dir + '/' + entry.name);
        }
      };
      for (const e of entries) await walk(e, '');
      return pickDropped(out);
    }
    let fileInput = null;
    function openDialog() {
      if (!fileInput) {
        fileInput = document.createElement('input'); fileInput.type = 'file'; fileInput.multiple = true; fileInput.hidden = true;
        fileInput.accept = '.hdr,.pic,.json,.webp,.jpg,.jpeg,.png,.avif';
        fileInput.addEventListener('change', () => { if (fileInput.files.length) openFiles(fileInput.files); fileInput.value = ''; });
        root.append(fileInput);
      }
      fileInput.click();
    }
    if (glob.openFiles) {
      root.addEventListener('dragover', (e) => { e.preventDefault(); dropEl.hidden = false; dropEl.classList.add('pv-over'); });
      root.addEventListener('dragleave', (e) => { if (!e.relatedTarget) { dropEl.classList.remove('pv-over'); dropEl.hidden = !!cur; } });
      root.addEventListener('drop', async (e) => {
        e.preventDefault(); dropEl.classList.remove('pv-over'); dropEl.hidden = !!cur;
        // read everything we may need NOW: the drop data is gone after the first await
        const plain = [...e.dataTransfer.files], items = [...(e.dataTransfer.items || [])].map((i) => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
        const dirs = items.filter((x) => x.isDirectory).map((x) => x.name);
        let files = plain;                                   // only files: take them as they are (works everywhere, also file://)
        if (dirs.length) {
          try {
            files = await Promise.race([filesFromDrop(items), new Promise((res, rej) => setTimeout(() => rej(new Error('reading the folder took too long')), 8000))]);
          } catch (err) {                                    // a page opened from disk (file://): Chrome refuses to read dropped folders this way
            console.warn('panoview: folder reading failed', err);
            toast(`Folders cannot be dropped into a page opened from disk (${dirs.join(', ')}). Open the folder and drop its files `
              + '(pano.json, base.webp, gain.webp) together, use "Open…", or use HDRPano-View.exe.');
            return;
          }
        }
        if (!files.length) { toast('Nothing could be read from what was dropped. Try "Open…" instead.'); return; }
        openFiles(files);
      });
    }
    function loadScene(id, pitch, yaw, hfov) {
      if (!scenes) throw new Error('panoview: no scenes configured');
      emit('scenechange', id);
      return show(id, { pitch, yaw, hfov });
    }

    // ---------- motion sensor
    const hasSensor = typeof window.DeviceOrientationEvent !== 'undefined' && COARSE;
    function onOrient(e) {
      if (e.alpha === null || e.beta === null) return;
      orient.q = [e.alpha, e.beta, e.gamma];
      redraw();
    }
    function applyOrientation() {
      // device orientation (alpha, beta, gamma: Z-X'-Y'') and screen angle -> camera directions (as three.js does)
      const [al, be, ga] = orient.q.map((x) => x * D2R);
      const so = ((screen.orientation && screen.orientation.angle) || window.orientation || 0) * D2R;
      const qmul = (a, b) => [a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1], a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
        a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3], a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2]];
      const c1 = Math.cos(be / 2), s1 = Math.sin(be / 2), c2 = Math.cos(al / 2), s2 = Math.sin(al / 2), c3 = Math.cos(-ga / 2), s3 = Math.sin(-ga / 2);
      let q = [s1 * c2 * c3 + c1 * s2 * s3, c1 * s2 * c3 - s1 * c2 * s3, c1 * c2 * s3 - s1 * s2 * c3, c1 * c2 * c3 + s1 * s2 * s3];   // Euler YXZ (x=beta, y=alpha, z=-gamma)
      q = qmul(q, [-Math.SQRT1_2, 0, 0, Math.SQRT1_2]);              // the camera looks out of the back of the device
      q = qmul(q, [0, 0, -Math.sin(so / 2), Math.cos(so / 2)]);      // screen turned
      const rot = (v) => {                                           // v' = q v q*
        const [x, y, z, w] = q, ix = w * v[0] + y * v[2] - z * v[1], iy = w * v[1] + z * v[0] - x * v[2], iz = w * v[2] + x * v[1] - y * v[0], iw = -x * v[0] - y * v[1] - z * v[2];
        return [ix * w + iw * -x + iy * -z - iz * -y, iy * w + iw * -y + iz * -x - ix * -z, iz * w + iw * -z + ix * -y - iy * -x];
      };
      const f = rot([0, 0, -1]), r = rot([1, 0, 0]);
      const yaw = Math.atan2(f[0], -f[2]) / D2R, pitch = Math.asin(clamp(f[1], -1, 1)) / D2R;
      if (orient.offset === null) orient.offset = V.yaw - yaw;
      V.yaw = wrap180(yaw + orient.offset); V.pitch = pitch;
      // roll: the camera's right vector against the right / up vectors of the same yaw + pitch without roll
      const y = V.yaw * D2R, p = pitch * D2R;
      const right0 = [Math.cos(y - orient.offset * D2R), 0, Math.sin(y - orient.offset * D2R)];
      const up0 = [-Math.sin(p) * Math.sin(y - orient.offset * D2R), Math.cos(p), Math.sin(p) * Math.cos(y - orient.offset * D2R)];
      V.roll = Math.atan2(r[0] * up0[0] + r[1] * up0[1] + r[2] * up0[2], r[0] * right0[0] + r[1] * right0[1] + r[2] * right0[2]) / D2R;
      emit('viewchange');
    }
    async function startOrientation() {
      if (!hasSensor || orient) return;
      try {
        if (typeof DeviceOrientationEvent.requestPermission === 'function') {
          const r = await DeviceOrientationEvent.requestPermission();
          if (r !== 'granted') { toast('Motion sensor: access was not allowed. Reload the page and allow it, or check the browser settings (site settings, motion sensors).'); return; }
        }
      } catch (e) { toast('Motion sensor: not available here (' + (e.message || e) + ').'); return; }
      if (isFlat()) { toast('The motion sensor needs a panorama, not a flat picture.'); return; }
      setTimeout(() => { if (orient && !orient.q) { stopOrientation(); toast('This device sends no motion data. The browser may block its motion sensors (site settings, motion sensors).'); } }, 2000);
      userInput();
      orient = { offset: null, q: null };
      addEventListener('deviceorientation', onOrient);
      btnGyro && btnGyro.classList.add('pv-on');
      redraw();
    }
    function stopOrientation() {
      if (!orient) return;
      removeEventListener('deviceorientation', onOrient);
      orient = null; V.roll = 0;
      btnGyro && btnGyro.classList.remove('pv-on');
      redraw();
    }

    // ---------- controls
    const btn = (icon, title, fn) => { const b = document.createElement('button'); b.type = 'button'; b.title = title; b.setAttribute('aria-label', title); b.innerHTML = ICON[icon]; b.addEventListener('click', (e) => { e.stopPropagation(); fn(); }); b.addEventListener('pointerdown', (e) => e.stopPropagation()); ctl.append(b); return b; };
    const zoomBy = (f) => { userInput(); zoom(f); redraw(); };
    if (glob.showZoomCtrl) { btn('plus', 'Zoom in', () => zoomBy(0.8)); btn('minus', 'Zoom out', () => zoomBy(1.25)); }
    const fsOK = !!(root.requestFullscreen || root.webkitRequestFullscreen);
    function toggleFullscreen() {
      const fe = document.fullscreenElement || document.webkitFullscreenElement;
      if (fe) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
      else if (fsOK) (root.requestFullscreen || root.webkitRequestFullscreen).call(root);
    }
    if (glob.showFullscreenCtrl && fsOK) btn('full', 'Full screen (F)', toggleFullscreen);
    // which button does what: normally left = grab the picture, right = turn towards the pointer; this swaps them (for mice
    // and touch pads without a right button, and for a finger)
    const btnSteer = glob.showDragCtrl && glob.draggable ? btn('grab', '', () => { steer = !steer; store.set('hdrpano.steer', steer); syncSteer(); }) : null;
    function syncSteer() {
      if (!btnSteer) { steer = false; return; }
      btnSteer.innerHTML = ICON[steer ? 'steer' : 'grab']; btnSteer.classList.toggle('pv-on', steer); root.classList.toggle('pv-steer', steer);
      btnSteer.title = steer ? 'Dragging turns towards the pointer - click: grab the picture' : 'Dragging grabs the picture - click: turn towards the pointer';
      btnSteer.setAttribute('aria-label', btnSteer.title); btnSteer.setAttribute('aria-pressed', String(steer));
    }
    syncSteer();
    const btnGyro = glob.showOrientationCtrl && hasSensor ? btn('gyro', 'Steer with the motion sensor', () => (orient ? stopOrientation() : startOrientation())) : null;
    const onFs = () => { emit('fullscreenchange', !!(document.fullscreenElement || document.webkitFullscreenElement)); redraw(); };
    document.addEventListener('fullscreenchange', onFs); document.addEventListener('webkitfullscreenchange', onFs);

    // ---------- pointer, wheel, keys
    canvas.addEventListener('contextmenu', (e) => e.preventDefault());
    canvas.addEventListener('pointerdown', (e) => {
      root.focus({ preventScroll: true });
      userInput(); inertia = null;
      if (orient && e.pointerType !== 'mouse') stopOrientation();
      const mouse = e.pointerType === 'mouse';
      if (!mouse && spin && spin.held) {                         // second finger: zoom instead of turning
        spin.held = false; root.classList.remove('pv-spin');
        pointers.set(spin.id, { x: spin.x, y: spin.y, t: e.timeStamp, hist: [] });
      }
      if (glob.draggable && (mouse ? e.button === (steer ? 0 : 2) : steer && !pointers.size)) {
        try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* gone */ }
        const was = spin;
        spin = { id: e.pointerId, button: e.button, x0: e.clientX, y0: e.clientY, x: e.clientX, y: e.clientY, held: true, vx: was ? was.vx : 0, vy: was ? was.vy : 0 };
        root.classList.add('pv-spin'); redraw(); return;
      }
      if (!glob.draggable || e.button !== (mouse && steer ? 2 : 0)) return;
      try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* gone */ }
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY, t: e.timeStamp, hist: [] });
      root.classList.add('pv-drag');
    });
    canvas.addEventListener('pointermove', (e) => {
      if (spin && spin.held && e.pointerId === spin.id) { lastInput = performance.now(); spin.x = e.clientX; spin.y = e.clientY; return; }
      const prev = pointers.get(e.pointerId);
      if (!prev) return;
      const cur2 = { x: e.clientX, y: e.clientY, t: e.timeStamp, hist: prev.hist };
      pointers.set(e.pointerId, cur2);
      lastInput = performance.now();
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinch) zoom(pinch / d);
        pinch = d; redraw(); return;
      }
      if (pointers.size > 2) return;
      const H = Math.max(1, canvas.clientHeight), mx = -(cur2.x - prev.x) / H, my = (cur2.y - prev.y) / H;    // grab: the picture follows the pointer
      move(mx, my);
      cur2.hist.push([e.timeStamp, mx, my]); while (cur2.hist.length && e.timeStamp - cur2.hist[0][0] > 80) cur2.hist.shift();
      emit('viewchange'); redraw();
    });
    const endPointer = (e) => {
      if (spin && spin.held && e.pointerId === spin.id && (e.type !== 'pointerup' || e.button === spin.button)) { spin.held = false; root.classList.remove('pv-spin'); redraw(); return; }
      const p = pointers.get(e.pointerId);
      if (!p) return;
      pointers.delete(e.pointerId); pinch = 0;
      if (!pointers.size) root.classList.remove('pv-drag');
      if (!pointers.size && p.hist.length > 1 && e.type === 'pointerup' && glob.friction > 0) {
        const span = (e.timeStamp - p.hist[0][0]) / 1000;
        if (span > 0 && e.timeStamp - p.hist[p.hist.length - 1][0] < 60) {
          const sx = p.hist.reduce((s, h) => s + h[1], 0), sy = p.hist.reduce((s, h) => s + h[2], 0);
          inertia = { vx: sx / span, vy: sy / span }; redraw();
        }
      }
    };
    canvas.addEventListener('pointerup', endPointer); canvas.addEventListener('pointercancel', endPointer);
    canvas.addEventListener('dblclick', toggleFullscreen);
    canvas.addEventListener('wheel', (e) => {
      if (!glob.mouseZoom) return;
      e.preventDefault(); userInput();
      const dy = e.deltaMode === 1 ? e.deltaY * 33 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
      zoom(Math.exp(clamp(dy, -300, 300) * 0.001)); redraw();
    }, { passive: false });
    const KEY = { arrowleft: 'left', a: 'left', arrowright: 'right', d: 'right', arrowup: 'up', w: 'up', arrowdown: 'down', s: 'down',
      '+': 'in', '=': 'in', pageup: 'in', '-': 'out', _: 'out', pagedown: 'out' };
    const onKey = (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.('select,.pv-num')) return;
      const k = e.key.toLowerCase();
      if (!/^(shift|tab|capslock|escape|f\d+)$/.test(k)) autoStop();
      if (k === 'h') { root.classList.toggle('pv-bare'); e.preventDefault(); return; }
      if (k === 'v' && glob.panel !== false) { if (!isFlat()) setShift(P.shift > 0 ? 0 : P.back); e.preventDefault(); return; }
      if ((k === 'b' || (k === ' ' && !e.target.closest?.('button,summary,a,.pv-hs'))) && pair) { toggleAB(); e.preventDefault(); return; }
      if (k === 'p' && glob.panel !== false) { const c = pictureTypes(); if (c.length > 1) setPicture(c[(c.indexOf(Q.kind) + 1) % c.length]); e.preventDefault(); return; }
      if (glob.evKeys && /^[-+=_]$/.test(k)) { glob.ev = clamp(Math.round((evNow() + (k === '+' || k === '=' ? 1 : -1)) * 100) / 100, -10, 10); e.preventDefault(); redraw(); return; }
      if (k.startsWith('arrow') && e.target.type === 'range') return;
      if (k === 'f') { toggleFullscreen(); e.preventDefault(); return; }
      const a = KEY[k];
      if (!a || ((a === 'in' || a === 'out') && !glob.keyboardZoom)) return;
      e.preventDefault(); userInput(); keys.add(a); redraw();
    };
    const clearKeys = () => keys.clear();
    const onKeyUp = (e) => { const a = KEY[e.key.toLowerCase()]; if (a) keys.delete(a); };
    root.addEventListener('keydown', onKey); addEventListener('keyup', onKeyUp);
    // a viewer that fills the page gets the keys without a click into it first
    const onPageKey = (e) => {
      if (e.target !== document.body && e.target !== document.documentElement) return;
      if (root.clientWidth >= innerWidth * 0.8 && root.clientHeight >= innerHeight * 0.8) onKey(e);
    };
    document.addEventListener('keydown', onPageKey);
    root.addEventListener('blur', () => keys.clear()); addEventListener('blur', clearKeys);
    const ro = new ResizeObserver(() => { layoutPanel(); redraw(); }); ro.observe(root);
    const hdrMQ = typeof matchMedia === 'function' ? matchMedia('(dynamic-range: high)') : null;
    const onHdr = () => { if (gpu) { peak = gpu.hdr ? loadPeak() : 1; redraw(); } };
    hdrMQ && hdrMQ.addEventListener && hdrMQ.addEventListener('change', onHdr);
    // own pointer only where the picture can be brighter than ordinary white
    const dropCursor = glob.hdrCursor === false ? null : hdrCursor(root,
      () => !!(gpu && gpu.hdr && cur && (cur.src.hdr ? hdrOn : glob.ev > 0)),
      (t) => (root.classList.contains('pv-spin') ? 'move' : root.classList.contains('pv-drag') ? 'grabbing' : t === canvas ? (steer ? 'move' : 'grab')
        : t.closest('select,.pv-num') ? null : t.closest('button,a,summary,label,input,output,.pv-hs') ? 'hand' : 'arrow'));

    // ---------- panel (the control box)
    let panel = null, box = null, panelSet = false, addBtn = () => null;
    const syncs = [];
    function setShift(v) { P.shift = clamp(v, 0, 1); if (P.shift > 0) P.back = P.shift; store.set('hdrpano.shift.' + P.mode, P.shift); redraw(); }
    const evNow = () => (isNum(glob.ev) ? glob.ev : cur ? cur.src.ev : 0);
    const isOpen = () => !!panel && !panel.classList.contains('pv-folded');
    function setPanel(open) {
      if (!panel) return;
      panel.classList.toggle('pv-folded', !open);
      const f = panel.firstChild; f.textContent = open ? '▾' : '▸'; f.title = open ? 'Collapse panel' : 'Show panel';
      f.setAttribute('aria-label', f.title); f.setAttribute('aria-expanded', String(!!open));
      redraw();
    }
    function layoutPanel() {
      if (!panel) return;
      const h = root.clientHeight;
      root.classList.toggle('pv-low', h < 620 && root.clientWidth > 360);   // beside the buttons instead of below them
      box.style.maxHeight = Math.max(60, h - 56) + 'px';
    }
    function panelForScene() {               // open for HDR packages, collapsed for ordinary panoramas; a click of the visitor wins
      if (!panel || panelSet) return;
      let framed = false; try { framed = window.self !== window.top; } catch (e) { framed = true; }
      const roomy = root.clientHeight >= 480 && root.clientWidth >= 600;
      setPanel(glob.panel === 'open' || (glob.panel !== 'closed' && !!cur.src.hdr && roomy && !framed));
    }
    function resetView() {
      if (!startView) return;
      userInput(); inertia = null; if (orient) stopOrientation();
      startProj(startView.st); V.yaw = startView.yaw; V.pitch = startView.pitch; V.hfov = startView.hfov; redraw();
    }
    // the view as stored in pano.json ("view"); only what differs from a normal view without shift is named
    function getView() {
      const r = (x, n) => +x.toFixed(n);
      if (isFlat()) return { zoom: r(V.zoom, 3), cx: r(V.cx, 4), cy: r(V.cy, 4) };
      const v = { yaw: r(wrap180(V.yaw), 1), pitch: r(V.pitch, 1), fov: r(vfov(), 1) };
      if (P.mode !== 'normal') { v.persp = P.mode; v.strength = r(P.k, 2); }
      if (P.shift > 0) v.shift = r(P.shift, 2);
      if (P.mode === 'piranesi') { v.middle = r(P.mid, 2); v.soft = r(P.soft, 2); }
      return v;
    }
    const VIEW_KEYS = ['strength', 'shift', 'middle', 'soft', 'zoom', 'cx', 'cy'];
    function setView(v) {                    // only what is given changes
      const has = (k) => v[k] !== undefined && v[k] !== null && Number.isFinite(+v[k]);
      anim = null; inertia = null;
      if (v.persp && PROJ[v.persp]) { const keep = { zoom: V.zoom, cx: V.cx, cy: V.cy }; startProj({ ...keep, persp: v.persp }); }
      if (has('strength')) P.k = clamp(+v.strength, 0, 1);
      if (has('shift')) { P.shift = clamp(+v.shift, 0, 1); if (P.shift) P.back = P.shift; }
      if (has('middle')) P.mid = clamp(+v.middle, 0, 1);
      if (has('soft')) P.soft = clamp(+v.soft, 0, 1);
      for (const k of ['zoom', 'cx', 'cy']) if (has(k)) V[k] = +v[k];
      if (has('yaw')) V.yaw = +v.yaw;
      if (has('pitch')) V.pitch = +v.pitch;
      if (has('fov')) setVfov(+v.fov);
      clampView(); emit('viewchange'); redraw();
    }
    function setStartView(v, ev) {           // "Reset view" / "Reset EV" go back to this from now on (after saving it)
      const st = { persp: v.persp, vfov: v.fov }; for (const k of VIEW_KEYS) if (isNum(v[k])) st[k] = v[k];
      if (!st.shift) st.shift = 0;
      startView = { yaw: isNum(v.yaw) ? v.yaw : V.yaw, pitch: isNum(v.pitch) ? v.pitch : V.pitch, hfov: V.hfov, st };
      if (isNum(ev) && cur) { cur.src.ev = ev; cur.src.preset = true; redraw(); }
    }
    function buildPanel() {
      const mk = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt !== undefined) e.textContent = txt; return e; };
      const num = (get, set, min, max, fmt) => {             // a value: double click to type it
        const o = mk('output'); o.title = 'Double-click to type a value';
        o.addEventListener('dblclick', (e) => {
          e.stopPropagation();
          const i = mk('input', 'pv-num'); i.type = 'text'; i.inputMode = 'decimal'; i.value = String(+get().toFixed(2)); i.setAttribute('aria-label', 'value');
          o.style.display = 'none'; o.after(i); i.focus(); i.select();
          let done = false;
          const end = (ok) => { if (done) return; done = true; const v = parseFloat(i.value.replace(',', '.')); if (ok && Number.isFinite(v)) { userInput(); set(clamp(v, min(), max())); } i.remove(); o.style.display = ''; redraw(); };
          i.addEventListener('keydown', (k) => { k.stopPropagation(); if (k.key === 'Enter') end(true); else if (k.key === 'Escape') end(false); });
          i.addEventListener('blur', () => end(true));
        });
        syncs.push(() => { const t = fmt(get()); if (o.value !== t) o.value = t; });
        return o;
      };
      const slider = (name, title, min, max, step, get, set, fmt, show, into) => {
        const r = mk('div', 'pv-r'), l = mk('label', '', name), i = mk('input');
        i.type = 'range'; i.min = min; i.max = max; i.step = step; i.setAttribute('aria-label', name); r.title = title;
        i.addEventListener('input', () => { set(+i.value); redraw(); });
        i.addEventListener('pointerup', () => root.focus({ preventScroll: true }));
        r.append(l, i, num(get, set, () => min, () => max, fmt)); (into || box).append(r);
        syncs.push(() => { r.hidden = show ? !show() : false; if (document.activeElement !== i || +i.value !== get()) i.value = get(); });
      };
      panel = mk('div', 'pv-panel'); box = mk('div', 'pv-box');
      const fold = mk('button', 'pv-fold'); fold.type = 'button';
      fold.addEventListener('click', () => { panelSet = true; setPanel(!isOpen()); root.focus({ preventScroll: true }); });
      panel.append(fold, box);
      const top = mk('div', 'pv-r');
      const push = (txt, title, fn) => { const b = mk('button', '', txt); b.type = 'button'; b.title = title; b.addEventListener('click', () => { fn(); root.focus({ preventScroll: true }); redraw(); }); top.append(b); return b; };
      if (glob.openFiles && glob.showOpen !== false) push('Open…', 'Open a .hdr, a picture or the files of a package', openDialog);
      const mode = push('HDR', 'Toggle HDR / SDR comparison', () => { if (peak > 1) hdrOn = !hdrOn; });
      const bEv = push('Reset EV', '', () => { glob.ev = pair && cur ? cur.src.ev : curCfg && !curCfg.opened && isNum(config.ev) ? config.ev : null; });
      push('Reset view', 'Back to the start view', resetView);
      // one list (like other pano viewers): "View" = how it is drawn, "Picture is" = how the picture is read
      const sel = mk('select'); sel.setAttribute('aria-label', 'Projection');
      sel.title = 'Projection. View: how the view is drawn - normal, Panini (very wide with straight verticals), Fisheye (up to 270°), Little planet (looking straight down, up to 330°). Picture is (P): how the picture is read - 360° panorama, flat picture (a panorama: unrolled), light probes.';
      sel.addEventListener('change', () => {
        userInput(); const [what, v] = sel.value.split(':');
        if (what === 'p') setPicture(v); else { if (orient) stopOrientation(); setMode(v); }
        root.focus({ preventScroll: true }); redraw();
      });
      top.append(sel);
      const bAB = push('A/B', 'Original / web version (B)', toggleAB);
      box.append(top);
      const hdrPic = () => !!(cur && cur.src.hdr), pano = () => !isFlat();
      let sig = '';
      syncs.push(() => {
        mode.hidden = !!cur && !hdrPic(); const on = peak > 1 && hdrOn; mode.textContent = on ? 'HDR' : 'SDR'; mode.classList.toggle('pv-on', on);
        mode.title = peak > 1 ? 'Toggle HDR / SDR comparison' : 'HDR not available on this browser / display';
        const auto = hdrPic() && !cur.src.preset; bEv.textContent = auto ? 'Auto EV' : 'Reset EV'; bEv.title = auto ? 'Automatic exposure (log-average to mid grey)' : 'Back to the stored exposure';
        bAB.hidden = !(pair && !pair.linked); bAB.textContent = pair && cur === pair.a ? 'A → B' : 'B → A';
        const types = pictureTypes(), now = [types.join(), Q.kind, P.mode === 'piranesi'].join('|');
        if (now !== sig && document.activeElement !== sel) {     // rebuild only when something in it changes
          sig = now;
          const g1 = mk('optgroup'); g1.label = 'View';
          for (const m in PROJ) if (m !== 'piranesi' || P.mode === m) { const o = new Option(PROJ[m].name, 'v:' + m); o.disabled = isFlat(); g1.append(o); }
          const g2 = mk('optgroup'); g2.label = 'Picture is';
          for (const t of types) g2.append(new Option((t === Q.kind ? '✓ ' : '\u2003') + KIND_NAMES[t], 'p:' + t));
          sel.replaceChildren(g1, ...(types.length > 1 ? [g2] : []));
        }
        if (document.activeElement !== sel) sel.value = isFlat() ? 'p:flat' : 'v:' + P.mode;
      });
      const sign = (v) => (v > 0 ? '+' : '') + v.toFixed(1);
      slider('Exposure', 'Brightness in stops', -10, 10, 0.1, evNow, (v) => { glob.ev = v; }, sign);
      slider('Peak', 'Brightest output, as a multiple of ordinary white', 1, 16, 0.5, () => store.get('hdrpano.peak', 12), (v) => { store.set('hdrpano.peak', v); if (peak > 1 || gpu.hdr) peak = v; }, (v) => +v.toFixed(2) + '×', () => hdrPic() && !!(gpu && gpu.hdr));
      slider('Dynamic range', '100 % = the full HDR picture. If bright windows and skies burn out on your screen: move it left only until they show faint detail. Shared with the HDR viewer and the showreel.',
        0, 100, 1, () => 100 - Math.round(fitS * 100), (v) => { fitS = 1 - v / 100; store.set('dativ-hdr-fit', Math.round(fitS * 100)); }, (v) => v + '%', hdrPic);
      const vr = mk('div', 'pv-r'); vr.append(mk('label', '', 'View'));
      // [name, get, set, min, max] for panoramas (degrees) and for flat pictures (percent)
      const vf = (A, B) => {
        const s = mk('span', 'pv-vf'), nm = mk('span'), now = () => (isFlat() ? B : A);
        s.append(nm, ' ', num(() => now()[1](), (v) => { now()[2](v); emit('viewchange'); }, () => now()[3], () => (isFlat() ? B[4] : typeof A[4] === 'function' ? A[4]() : A[4]),
          (v) => (isFlat() ? v.toFixed(B[0] === 'zoom' ? 0 : 1) + '%' : v.toFixed(1) + '°')));
        syncs.push(() => { const t = now()[0]; if (nm.textContent !== t) nm.textContent = t; }); vr.append(s);
      };
      vf(['yaw', () => V.yaw, (v) => { V.yaw = wrap180(v); }, -360, 360], ['x', () => V.cx * 100, (v) => { V.cx = v / 100; }, 0, 100]);
      vf(['tilt', () => V.pitch, (v) => { V.pitch = v; }, -90, 90], ['y', () => V.cy * 100, (v) => { V.cy = v / 100; }, 0, 100]);
      vf(['fov', vfov, setVfov, 5, () => PD().wide || (P.mode === 'normal' ? glob.maxVfov : 170)], ['zoom', () => V.zoom * 100, (v) => { V.zoom = v / 100; }, 5, 6400]);
      box.append(vr);
      slider('Panini', 'Panini strength (0 = normal perspective, 1 = classic Panini)', 0, 1, 0.01, () => P.k, (v) => { P.k = v; store.set('hdrpano.k.panini', v); }, (v) => v.toFixed(2), () => pano() && P.mode === 'panini');
      slider('Shift', 'Shift (V): like a shift lens - looking up or down slides the picture instead of tilting it, so verticals stay vertical', 0, 100, 1, () => Math.round(P.shift * 100), (v) => setShift(v / 100), (v) => v + '%', () => pano() && !PD().wide);
      if (glob.experimental) {
        const ex = mk('details', 'pv-exp'), r = mk('div', 'pv-r'), isPir = () => P.mode === 'piranesi', pc = (v) => v + '%';
        ex.append(mk('summary', '', 'experimental'), r); ex.open = !!store.get('hdrpano.exp.open', false);
        ex.addEventListener('toggle', () => store.set('hdrpano.exp.open', ex.open));
        const b = mk('button', '', 'Piranesi'); b.type = 'button';
        b.title = "Piranesi view: normal in the middle, towards the sides the near facades are squeezed so that equal elements shrink evenly - after Bruno Postle's discovery of Piranesi's perspective trick. Verticals stay vertical, up to 170°.";
        b.addEventListener('click', () => { userInput(); if (orient) stopOrientation(); setMode(isPir() ? 'normal' : 'piranesi'); root.focus({ preventScroll: true }); redraw(); });
        r.append(b); box.append(ex);
        slider('strength', 'Blend normal ↔ Piranesi', 0, 100, 1, () => Math.round(P.k * 100), (v) => { P.k = v / 100; store.set('hdrpano.k.piranesi', P.k); }, pc, isPir, ex);
        slider('middle', 'Piranesi: how much of the width keeps the normal perspective (0 = squeezed right from the middle, 100 = only at the very edge)', 0, 100, 1, () => Math.round(P.mid * 100), (v) => { P.mid = v / 100; store.set('hdrpano.pir.mid', P.mid); }, pc, isPir, ex);
        slider('soft', 'Piranesi: how gently the squeeze sets in at the border of the middle (0 = abrupt, 100 = very gentle, strongest at the edge)', 0, 100, 1, () => Math.round(P.soft * 100), (v) => { P.soft = v / 100; store.set('hdrpano.pir.soft', P.soft); }, (v) => String(v), isPir, ex);
        syncs.push(() => { ex.hidden = isFlat(); b.classList.toggle('pv-on', isPir()); });
      }
      const extra = mk('div', 'pv-r'); extra.hidden = true; box.append(extra);       // addButton()
      addBtn = (text, title, fn) => { const b = mk('button', '', text); b.type = 'button'; b.title = title || ''; b.addEventListener('click', () => fn(b)); extra.hidden = false; extra.append(b); return b; };
      const info = mk('div', 'pv-info2'), help = mk('div', 'pv-help');
      const size = (e) => (e.tex.cube ? `cube 6×${e.tex.w}` : `${e.src.w}×${e.src.h}`);
      const deg = (r) => +(r / D2R).toFixed(1) + '°';
      const type = () => ({ flat: 'flat', mirror: 'mirror ball', angular: 'angular map', cyl: 'cylindrical ' + deg(Q.hspan) }[Q.kind]
        || (Q.hspan > 2 * Math.PI - 1e-3 && Q.vspan > Math.PI - 1e-3 ? '' : `partial ${deg(Q.hspan)}×${deg(Q.vspan)}`));
      const line = (e, name) => {                            // the technical line of one picture
        const s = e.src, m = s.meta || {};
        return [name, size(e), type(), s.hdr ? '' : 'LDR', (s.bytes / 1e6).toFixed(1) + ' MB', isNum(s.max) ? 'max ' + s.max.toFixed(1) : '',
          m.stats ? `err ${m.stats.errMeanStops}/${m.stats.errP99Stops} st` : '', s.ms.toFixed(0) + ' ms', s.preset ? 'EV preset ' + s.ev : ''].filter(Boolean).join(' · ');
      };
      syncs.push(() => {
        const name = cur && ((curCfg && curCfg.title) || cur.src.title);
        const t = !glob.details ? (cur ? [name, size(cur), type(), hdrPic() ? (peak > 1 ? 'HDR output' : 'HDR picture, SDR output') : ''].filter(Boolean).join(' · ') : '')
          : [gpu ? gpu.note : '', ...(pair ? [pair.a, pair.b].map((e, i) => (e === cur && !pair.linked ? '▶ ' : '   ') + 'AB'[i] + ': ' + line(e, e.src.title)) : cur ? [line(cur, name)] : [])].filter(Boolean).join('\n');
        if (info.textContent !== t) info.textContent = t;
        const pm = glob.evKeys ? ' · wheel: zoom · +/−: exposure ±1 stop' : ' · wheel, +/−: zoom';
        const u = (steer ? 'drag: turn · right-drag: grab' : 'drag: look · right-drag: turn') + pm + ' · dbl-click/F: full screen · V: shift · P: picture type'
          + (pair && !pair.linked ? ' · B: A/B' : '') + ' · H: hide buttons and panel';
        if (help.textContent !== u) help.textContent = u;
      });
      box.append(info, help);
      for (const ev of ['wheel', 'dblclick']) panel.addEventListener(ev, (e) => e.stopPropagation());
      panel.addEventListener('input', () => { lastInput = performance.now(); });
      root.append(panel);
      syncPanel = () => { if (isOpen()) for (const f of syncs) f(); };
      setPanel(false); layoutPanel();
    }
    if (glob.panel !== false) buildPanel();

    // ---------- public object
    const animTo = (p, y, h, ms, cb) => {
      ms = ms === false ? 0 : isNum(ms) ? ms : 1000;
      const p1 = isNum(p) ? p : V.pitch, y1 = isNum(y) ? y : V.yaw, h1 = isNum(h) ? h : V.hfov;
      if (!ms) { V.pitch = p1; V.yaw = y1; V.hfov = h1; anim = null; clampView(); emit('viewchange'); redraw(); cb && cb(); return; }
      anim = { t0: performance.now(), ms, y0: V.yaw, dy: wrap180(y1 - V.yaw), p0: V.pitch, p1, h0: V.hfov, h1, cb }; redraw();
    };
    const api = {
      version: VERSION,
      getYaw: () => V.yaw, getPitch: () => V.pitch, getHfov: () => V.hfov, getRoll: () => V.roll,
      setYaw(y, ms, cb) { animTo(null, y, null, ms, cb); return api; },
      setPitch(p, ms, cb) { animTo(p, null, null, ms, cb); return api; },
      setHfov(h, ms, cb) { animTo(null, null, h, ms, cb); return api; },
      lookAt(p, y, h, ms, cb) { animTo(p, y, h, ms, cb); return api; },
      getHfovBounds: () => [lim.minHfov, lim.maxHfov],
      setHfovBounds(b) { lim.minHfov = b[0]; lim.maxHfov = b[1]; redraw(); return api; },
      getScene: () => sceneId,
      loadScene,
      getConfig: () => (cur ? Object.assign({}, curCfg, { title: curCfg.title || cur.src.title }) : null),
      getContainer: () => root,
      getRenderer: () => (gpu ? { kind: gpu.kind, hdr: !!gpu.hdr } : null),
      getPanoInfo: () => (cur ? { kind: cur.src.kind, width: cur.tex.w, height: cur.tex.h, hdr: !!cur.src.hdr, title: cur.src.title, meta: cur.src.meta,
        picture: Q.kind, titles: pair ? [pair.a.src.title, pair.b.src.title] : [cur.src.title] } : null),
      startAutoRotate(speed, pitch) { autoOwn = true; autoDelay = glob.autoRotateInactivityDelay; autoSpeed = isNum(speed) ? speed : autoSpeed || -2; if (isNum(pitch)) glob.autoRotatePitch = pitch; autoOn = true; redraw(); return api; },
      stopAutoRotate() { autoOwn = true; autoDelay = -1; autoOn = false; autoRamp = 0; return api; },
      startOrientation, stopOrientation, isOrientationActive: () => !!orient, isOrientationSupported: () => hasSensor,
      toggleFullscreen, isLoaded: () => loaded,
      mouseEventToCoords(e) { const r = canvas.getBoundingClientRect(); return screenToDir(e.clientX - r.left, e.clientY - r.top); },
      setExposure(ev) { glob.ev = isNum(ev) ? ev : null; redraw(); return api; },
      getExposure: evNow,
      setPanel(open) { panelSet = true; setPanel(open); return api; }, isPanelOpen: isOpen,
      setProjection(m, o) { setMode(m); if (o && isNum(o.strength)) P.k = clamp(o.strength, 0, 1); if (o && isNum(o.shift)) P.shift = clamp(o.shift, 0, 1); redraw(); return api; },
      getView, setStartView, setView(v) { setView(v || {}); return api; }, resetView() { resetView(); return api; },
      setPictureType(k) { setPicture(k); return api; }, getPictureTypes: pictureTypes, toggleAB() { toggleAB(); return api; },
      openFiles, openDialog, toast, addButton: (text, title, fn) => addBtn(text, title, fn),
      getProjection: () => ({ mode: P.mode, strength: P.k, shift: P.shift, fov: vfov() }),
      on(type, fn) { (listeners[type] = listeners[type] || []).push(fn); return api; },
      off(type, fn) { if (!type) { for (const k in listeners) delete listeners[k]; } else if (!fn) delete listeners[type]; else listeners[type] = (listeners[type] || []).filter((f) => f !== fn); return api; },
      resize() { redraw(); return api; },
      destroy() {
        destroyed = true; loadToken++;
        ro.disconnect(); stopOrientation(); dropCursor && dropCursor();
        document.removeEventListener('keydown', onPageKey); removeEventListener('keyup', onKeyUp); removeEventListener('blur', clearKeys);
        document.removeEventListener('fullscreenchange', onFs); document.removeEventListener('webkitfullscreenchange', onFs);
        hdrMQ && hdrMQ.removeEventListener && hdrMQ.removeEventListener('change', onHdr);
        clearTimeout(toastTimer);
        if (gpu) { for (const e of cache.values()) gpu.drop(e.tex); gpu.destroy(); }
        cache.clear(); root.replaceChildren(); root.classList.remove('pv-root', 'pv-steer', 'pv-bare', 'pv-low', 'pv-spin', 'pv-drag');
      },
    };
    const first = scenes ? (glob.firstScene || Object.keys(scenes)[0]) : null;
    if (scenes) sceneId = first;
    show(first);
    return api;
  }

  window.panoview = { viewer, version: VERSION };
})();
