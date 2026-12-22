/* Wall panel for tablets that are too old for the Home Assistant frontend.
   ES5 only: no let/const, arrow functions, template strings, promises or fetch. tests/check_es5.js enforces the syntax. */
(function () {
  'use strict';
  var query = location.search;
  var DEMO = query.indexOf('demo') >= 0;
  var STALE_MS = 4 * 3600 * 1000;   // a sensor silent for this long is shown as "No data"
  var cfg = null, states = {}, paused = false, showMore = false, tiles = [];
  var pending = {};                 // entity -> { state, until }: what we just asked for, shown until HA confirms
  var settle = {}, before = {};     // see trackSettle()
  var armed = null, armTimer = 0;   // key of the tile waiting for a second tap
  var wakeUntil = 0, message = null;

  var TEXT = {
    en: {
      on: 'On', off: 'Off', offline: 'Offline', missing: 'Not found', home: 'Home', away: 'Away', unknown: 'Unknown',
      locked: 'Locked', unlocked: 'Unlocked', lock: 'Lock ', occupied: 'Occupied', empty: 'Empty', more: 'More', less: 'Back',
      humidity: 'Humidity ', wind: 'Wind ', nodata: 'No data', synced: 'Updated ', demo: 'Demo data', again: 'Tap again',
      run: 'Run', set: 'Set ', inside: 'Inside ', panel: 'Panel', paused: 'Paused',
      pausedLong: 'Too many actions. Controls are paused.', noconn: 'Cannot reach Home Assistant, retrying',
      failed: 'That did not work', wait: 'Just started, wait a moment', am: 'AM', pm: 'PM',
      days: ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'],
      months: ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'],
      date: function (d, t) { return t.days[d.getDay()] + ', ' + t.months[d.getMonth()] + ' ' + d.getDate(); },
      weather: { 'clear-night': 'Clear', sunny: 'Sunny', partlycloudy: 'Partly cloudy', cloudy: 'Cloudy', fog: 'Fog', rainy: 'Rain',
        pouring: 'Heavy rain', lightning: 'Thunder', 'lightning-rainy': 'Storms', snowy: 'Snow', 'snowy-rainy': 'Sleet', hail: 'Hail',
        windy: 'Windy', 'windy-variant': 'Windy', exceptional: 'Alert' }
    },
    zh: {
      on: '开', off: '关', offline: '离线', missing: '找不到', home: '在家', away: '外出', unknown: '未知',
      locked: '已锁', unlocked: '未锁', lock: '上锁：', occupied: '有人', empty: '无人', more: '更多', less: '返回',
      humidity: '湿度 ', wind: '风 ', nodata: '无数据', synced: '已更新 ', demo: '演示数据', again: '再点一次',
      run: '运行', set: '设定 ', inside: '室内 ', panel: '面板', paused: '已暂停',
      pausedLong: '操作过多，控制已暂停', noconn: '连不上 Home Assistant，重试中',
      failed: '操作失败', wait: '刚刚启动过，请稍等', am: '上午', pm: '下午',
      date: function (d) { return (d.getMonth() + 1) + '月' + d.getDate() + '日 星期' + '日一二三四五六'.charAt(d.getDay()); },
      weather: { 'clear-night': '晴', sunny: '晴', partlycloudy: '多云', cloudy: '阴', fog: '雾', rainy: '雨', pouring: '大雨',
        lightning: '雷', 'lightning-rainy': '雷雨', snowy: '雪', 'snowy-rainy': '雨夹雪', hail: '冰雹', windy: '有风',
        'windy-variant': '有风', exceptional: '异常' }
    }
  };
  var T = TEXT.en;
  var ICONS = {
    light: '<path d="M8.5 3h7l2.5 6.5h-12L8.5 3zM12 9.5V20M8.5 21h7"/>',
    media_player: '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M8 21h8M12 17v4"/>',
    fan: '<circle cx="12" cy="12" r="1.5"/><path d="M12 10.5C11 6 13 3 15.5 4.5S14 10 12 10.5zM13.5 12c4.5-1 7.5 1 6 3.5S14 14 13.5 12zM10.5 12.5c-1 4.5-4.5 6.5-5.5 4S9 12 10.5 12.5z"/>',
    climate: '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9"/>',
    run: '<path d="M8 5l11 7-11 7V5z"/>',
    other: '<path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0V8zM12 16v5"/>'
  };

  function $(id) { return document.getElementById(id); }
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function domain(id) { return id.split('.')[0]; }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; });
  }
  // Rebuild a part of the page only when it changed. On an old tablet this keeps the refresh from flickering.
  function put(id, html) {
    var el = $(id);
    if (el._html !== html) { el._html = html; el.innerHTML = html; }
  }
  function text(id, s) { var el = $(id); if (el.textContent !== s) el.textContent = s; }

  function request(method, path, body, done) {
    var x = new XMLHttpRequest();
    x.open(method, path, true);
    x.timeout = 10000;
    x.onload = function () {
      var data = null;
      try { data = JSON.parse(x.responseText); } catch (e) { /* handled as an error below */ }
      if (x.status >= 200 && x.status < 300 && data) done(0, data); else done(x.status || -1, data);
    };
    x.onerror = x.ontimeout = function () { done(-1, null); };
    if (body) { x.setRequestHeader('Content-Type', 'application/json'); x.send(JSON.stringify(body)); } else x.send();
  }

  // ---------- reading states ----------
  function raw(id) { return states[id] ? states[id].state : null; }
  function gone(s) { return s === null || s === 'unavailable' || s === 'unknown'; }
  function isOn(id, s) {
    if (gone(s)) return false;
    if (domain(id) === 'media_player') return s !== 'off' && s !== 'standby';
    if (domain(id) === 'climate') return s !== 'off';
    return s === 'on';
  }
  // Some TVs restart themselves in standby some minutes after they are switched off. HA then shows
  // unavailable and a short false "on". With settle_seconds on a tile, off -> unavailable starts a period
  // in which the tile stays off, until HA says off again or the tile is tapped.
  function trackSettle(next) {
    var all = allTiles(), i, id, now, was;
    for (i = 0; i < all.length; i++) {
      if (!all[i].settle_seconds) continue;
      id = all[i].entity; now = next[id] ? next[id].state : null; was = before[id];
      if (now === was) continue;
      if ((was === 'off' || was === 'standby') && now === 'unavailable') settle[id] = Date.now() + all[i].settle_seconds * 1000;
      else if (now === 'off' || now === 'standby') delete settle[id];
      before[id] = now;
    }
  }
  function allTiles() {
    var out = (cfg.tiles || []).slice(), rooms = cfg.rooms || [], i;
    for (i = 0; i < rooms.length; i++) out = out.concat(rooms[i].tiles || []);
    return out;
  }
  function shown(id) {
    var s = raw(id), p = pending[id];
    if (p) {
      if (Date.now() > p.until || isOn(id, s) === (p.state === 'on')) delete pending[id];
      else return p.state;
    }
    if (settle[id]) {
      if (Date.now() > settle[id]) delete settle[id];
      else return 'off';
    }
    return s;
  }
  function number(id) { var n = id ? parseFloat(raw(id)) : NaN; return isNaN(n) ? null : n; }
  function silent(id) {
    // iOS 12 returns NaN for timestamps with microseconds, which is what HA sends, so cut them to milliseconds.
    var t = states[id] && states[id].seen ? Date.parse(states[id].seen.replace(/(\.\d{3})\d+/, '$1')) : NaN;
    return !isNaN(t) && Date.now() - t > STALE_MS;
  }

  // ---------- drawing ----------
  function tileHtml(t) {
    var k = tiles.length, id = t.entity, d = domain(id), s = shown(id), a = states[id] ? states[id].attributes : {};
    var run = d === 'script' || d === 'scene', cls = 'tile', label, note = '', canTap;
    tiles.push(t);
    if (t.big) cls += ' big';
    canTap = !t.read_only && (run || ICONS[d] || d === 'switch' || d === 'input_boolean');
    if (s === null) { cls += ' off-line'; label = T.missing; canTap = false; }
    else if (run) label = armed === k ? T.again : T.run;
    else if (gone(s)) { cls += ' off-line'; label = T.offline; }
    else if (!canTap && !/^(on|off)$/.test(s)) label = s + (a.unit_of_measurement ? ' ' + a.unit_of_measurement : '');
    else label = isOn(id, s) ? T.on : T.off;
    if (!run && canTap && isOn(id, s)) cls += ' on';
    if (!canTap) cls += ' ro';
    if (armed === k) { cls += ' armed'; label = T.again; }
    if (d === 'climate' && !gone(s)) {
      if (isOn(id, s) && a.temperature != null) note = T.set + a.temperature + '°';
      if (a.current_temperature != null) note += (note ? ' · ' : '') + T.inside + a.current_temperature + '°';
    }
    return '<button type="button" class="' + cls + '" data-k="' + k + '"' + (canTap ? '' : ' disabled') + '>' +
      '<span class="hd"><span class="ico"><svg viewBox="0 0 24 24">' + (run ? ICONS.run : ICONS[d] || ICONS.other) + '</svg></span>' +
      '<span class="st">' + esc(label) + '</span></span><span class="mid">' + (t.big ? climateHtml(roomOf(id)) : '') + '</span>' +
      '<span class="n">' + esc(t.name || id) + (note ? '<small>' + esc(note) + '</small>' : '') + '</span></button>';
  }
  // The room a tile belongs to; a big tile shows its temperature and humidity.
  function roomOf(id) {
    var rooms = cfg.rooms || [], i, j, list;
    for (i = 0; i < rooms.length; i++)
      for (j = 0, list = rooms[i].tiles || []; j < list.length; j++) if (list[j].entity === id) return rooms[i];
    return {};
  }
  function climateHtml(room) {
    if (!room.temperature && !room.humidity) return '';
    var t = number(room.temperature), h = number(room.humidity), out = '', id = room.temperature || room.humidity;
    if (t !== null) out += '<b>' + Math.round(t * 10) / 10 + '°</b>';
    if (h !== null) out += '<i>' + Math.round(h) + '%</i>';
    if (t === null && h === null) out += '<em>' + T.offline + '</em>';
    else if (silent(id)) out += '<em>' + T.nodata + '</em>';
    return '<span class="clim">' + out + '</span>';
  }
  function row(name, value, cls) {
    return '<div><span>' + esc(name) + '</span><span class="chip ' + cls + '">' + esc(value) + '</span></div>';
  }
  function render() {
    var i, j, s, html = '', w = cfg.weather && states[cfg.weather], a, r;
    tiles = [];
    if (cfg.weather) {
      if (w) {
        a = w.attributes;
        html = '<b>' + (a.temperature != null ? Math.round(a.temperature) + '°' : '--') + '</b><div><strong>' + esc(T.weather[w.state] || w.state) + '</strong>' +
          (a.humidity != null ? '<span>' + T.humidity + esc(a.humidity) + '%</span>' : '') +
          (a.wind_speed != null ? '<span>' + T.wind + Math.round(a.wind_speed) + ' ' + esc(a.wind_speed_unit || '') + '</span>' : '') + '</div>';
      } else html = '<b>--</b><div><strong>' + T.missing + '</strong></div>';
    }
    put('weather', html); $('weather').hidden = !cfg.weather;

    html = '';
    for (i = 0; i < (cfg.people || []).length; i++) {
      s = raw(cfg.people[i].entity);
      html += row(cfg.people[i].name, gone(s) ? T.unknown : s === 'home' ? T.home : T.away, s === 'home' ? 'good' : '');
    }
    $('lockbtn').hidden = true;
    if (cfg.lock) {
      s = raw(cfg.lock.entity);
      html += row(cfg.lock.name, gone(s) ? T.unknown : s === 'locked' ? T.locked : T.unlocked, s === 'locked' || gone(s) ? '' : 'bad');
      $('lockbtn').hidden = !!cfg.lock.read_only || gone(s) || s === 'locked';
      text('lockbtn', T.lock + cfg.lock.name);
    }
    if (paused) html += row(T.panel, T.paused, 'bad');
    put('who', html); $('who').hidden = !html;

    html = '';
    for (i = 0; i < (cfg.tiles || []).length; i++) html += tileHtml(cfg.tiles[i]);
    put('grid', html);
    html = '';
    for (i = 0; i < (cfg.rooms || []).length; i++) {
      r = cfg.rooms[i]; s = r.presence ? raw(r.presence) : null;
      html += '<div class="room"><h2><span>' + esc(r.name) + '</span>' +
        (gone(s) ? '' : '<span class="chip ' + (s === 'on' ? 'good' : '') + '">' + (s === 'on' ? T.occupied : T.empty) + '</span>') + '</h2>' + climateHtml(r);
      for (j = 0; j < (r.tiles || []).length; j++) html += tileHtml(r.tiles[j]);
      html += '</div>';
    }
    put('more', html);
    $('grid').hidden = showMore; $('more').hidden = !showMore;
    $('morebtn').hidden = !(cfg.rooms || []).length;
    text('morebtn', showMore ? T.less : T.more);
    document.body.className = paused ? 'paused' : '';
    // iOS 12 has no dark mode setting, so follow the sun in HA.
    s = raw('sun.sun');
    document.documentElement.setAttribute('data-mode', s === 'above_horizon' || (s === null && daytime()) ? 'light' : 'dark');
  }
  function daytime() { var h = new Date().getHours(); return h >= 7 && h < 19; }
  function status(msg, bad) {
    text('status', msg);
    $('status').className = 'status' + (bad ? ' bad' : '');
  }
  function normalStatus() {
    var d = new Date();
    if (paused) status(T.pausedLong, true);
    else if (message && Date.now() < message.until) status(message.text, true);
    else status(DEMO ? T.demo : T.synced + time(d) + ':' + pad(d.getSeconds()), false);
  }
  function time(d) { return (cfg.clock_24h ? pad(d.getHours()) : d.getHours() % 12 || 12) + ':' + pad(d.getMinutes()); }
  function say(msg) { message = { text: msg, until: Date.now() + 6000 }; normalStatus(); }

  // ---------- refreshing and acting ----------
  var polling = false;
  function refresh() {
    if (DEMO) { render(); normalStatus(); return; }
    if (polling) return;
    polling = true;
    request('GET', 'states', null, function (err, data) {
      polling = false;
      if (err) { status(T.noconn, true); return; }
      trackSettle(data.states);
      states = data.states; paused = data.paused;
      render(); normalStatus();
    });
  }
  function act(id, action) {
    if (DEMO) {
      if (action === 'on' || action === 'off') states[id].state = domain(id) === 'climate' && action === 'on' ? 'cool' : action;
      if (action === 'lock') states[id].state = 'locked';
      render(); return;
    }
    request('POST', 'action', { entity_id: id, action: action }, function (err) {
      if (err) {
        delete pending[id];
        if (err === 423) paused = true;
        render();
        say(err === 429 ? T.wait : T.failed);
      }
      setTimeout(refresh, 600);
    });
  }
  function disarm() { clearTimeout(armTimer); armed = null; }
  function tap(e) {
    var el = e.target, t, id, d, on, k;
    while (el && el !== document && !(el.getAttribute && el.getAttribute('data-k') !== null)) el = el.parentNode;
    if (!el || el === document) { if (armed !== null) { disarm(); render(); } return; }
    k = +el.getAttribute('data-k'); t = tiles[k];
    if (!t || paused) return;
    id = t.entity; d = domain(id);
    if (t.confirm && armed !== k) {
      disarm(); armed = k; armTimer = setTimeout(function () { disarm(); render(); }, 4000);
      render(); return;
    }
    disarm();
    if (d === 'script' || d === 'scene') { render(); act(id, 'run'); return; }
    on = !isOn(id, shown(id));
    delete settle[id];
    // Show the result at once; HA can take a few seconds to confirm with cloud devices.
    pending[id] = { state: on ? 'on' : 'off', until: Date.now() + 6000 };
    render();
    act(id, on ? 'on' : 'off');
  }
  function clock() {
    var d = new Date(), h = d.getHours(), n = cfg.night_dim, night;
    put('clock', time(d) + (cfg.clock_24h ? '' : '<small>' + (h < 12 ? T.am : T.pm) + '</small>'));
    text('date', T.date(d, T));
    night = n && (n.from > n.to ? h >= n.from || h < n.to : h >= n.from && h < n.to);
    $('dim').hidden = !night || Date.now() < wakeUntil;
  }

  // ---------- start ----------
  function demoStates() {
    var s = {}, now = new Date().toISOString(), i, j, r, list = allTiles(), d;
    function add(id, state, attributes) { if (id) s[id] = { state: state, seen: now, attributes: attributes || {} }; }
    add('sun.sun', query.indexOf('day') >= 0 ? 'above_horizon' : 'below_horizon');
    add(cfg.weather, 'partlycloudy', { temperature: 14, humidity: 62, wind_speed: 11, wind_speed_unit: 'km/h' });
    for (i = 0; i < (cfg.people || []).length; i++) add(cfg.people[i].entity, i ? 'not_home' : 'home');
    if (cfg.lock) add(cfg.lock.entity, 'unlocked');
    for (i = 0; i < list.length; i++) {
      d = domain(list[i].entity);
      add(list[i].entity, d === 'climate' ? 'cool' : d === 'light' && i < 2 ? 'on' : 'off', d === 'climate' ? { temperature: 23, current_temperature: 24.5 } : {});
    }
    for (i = 0; i < (cfg.rooms || []).length; i++) {
      r = cfg.rooms[i];
      add(r.temperature, String(22.4 + i)); add(r.humidity, String(44 + i)); add(r.presence, i ? 'off' : 'on');
      for (j = 0; j < (r.tiles || []).length; j++) if (!s[r.tiles[j].entity]) add(r.tiles[j].entity, 'off');
    }
    return s;
  }
  function start() {
    request('GET', 'config', null, function (err, data) {
      if (err) { status(T.noconn, true); setTimeout(start, 5000); return; }
      cfg = data;
      T = TEXT[cfg.language] || TEXT.en;
      document.documentElement.lang = cfg.language || 'en';
      document.title = cfg.title || 'Home';
      if (DEMO) states = demoStates();
      clock(); setInterval(clock, 1000);
      render(); refresh(); setInterval(refresh, Math.max(2, cfg.refresh_seconds || 5) * 1000);
      document.addEventListener('click', tap, false);
      document.addEventListener('touchstart', function () { wakeUntil = Date.now() + 300000; clock(); }, false);
      $('morebtn').addEventListener('click', function () { disarm(); showMore = !showMore; render(); }, false);
      $('lockbtn').addEventListener('click', function () { if (!paused) act(cfg.lock.entity, 'lock'); }, false);
      // Pick up a new version of the page once a day, at 4 AM.
      var opened = new Date();
      setInterval(function () {
        var d = new Date();
        if (d.getHours() === 4 && d.getDate() !== opened.getDate()) location.reload();
      }, 600000);
    });
  }
  start();
})();
