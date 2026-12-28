/*
 * mail-gateway 管理界面脚本（无依赖、无内联事件，符合 CSP script-src 'self'）
 * 兼容根路径 / 与 fnOS 网关前缀 /app/mail-gateway。
 */
(function () {
  'use strict';

  var BASE = (function () {
    var p = location.pathname.replace(/\/index\.html?$/i, '/');
    return p.charAt(p.length - 1) === '/' ? p : p + '/';
  })();

  var REFRESH_MS = 20000;

  var TITLES = { overview: '概览', sessions: '会话', accounts: '账号', logs: '记录', api: '接入', settings: '设置' };
  var SUBS = { overview: '今日发送与账号状态', sessions: '接入方与专属发信密钥', accounts: '邮箱授权码池', logs: '发送历史', api: '发信 API 与临时高权限 Key', settings: '端口、均衡与重试' };
  var TABS = ['overview', 'sessions', 'accounts', 'logs', 'api', 'settings'];

  var ICONS = {
    overview: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20V11"/><path d="M10 20V4"/><path d="M16 20v-6"/><path d="M22 20H2"/></svg>',
    sessions: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="15" r="4"/><path d="M10.8 12.2 20 3"/><path d="M16 7l2.5 2.5"/><path d="M13 10l2 2"/></svg>',
    accounts: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="3"/><path d="M3.6 7.6 12 13l8.4-5.4"/></svg>',
    logs: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 6h12"/><path d="M8 12h12"/><path d="M8 18h12"/><circle cx="4" cy="6" r="0.6" fill="currentColor"/><circle cx="4" cy="12" r="0.6" fill="currentColor"/><circle cx="4" cy="18" r="0.6" fill="currentColor"/></svg>',
    api: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 8l-4 4 4 4"/><path d="M16 8l4 4-4 4"/><path d="M13.5 5l-3 14"/></svg>',
    settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.2 5.2l2.1 2.1M16.7 16.7l2.1 2.1M5.2 18.8l2.1-2.1M16.7 7.3l2.1-2.1"/></svg>',
    clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 1.8"/></svg>',
    check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M8.2 12.4l2.6 2.6 5-5.4"/></svg>',
    checkCircle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.8 2.8L16.2 9"/></svg>',
    alert: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4l8.5 15h-17z"/><path d="M12 10v4.2"/><circle cx="12" cy="17" r="0.4" fill="currentColor"/></svg>',
    minus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M8.5 12h7"/></svg>',
    refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 12a8 8 0 1 1-2.4-5.7"/><path d="M20 4.5v3.8h-3.8"/></svg>',
    plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
    send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 3 10.5 13.5"/><path d="M21 3l-6.5 18-4-7.5L3 9.5z"/></svg>',
    copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>',
    external: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/></svg>',
    info: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 11v5"/><circle cx="12" cy="7.8" r="0.4" fill="currentColor"/></svg>',
    key: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="8" cy="15" r="4"/><path d="M10.8 12.2 20 3"/><path d="M16 7l2.5 2.5"/><path d="M13 10l2 2"/></svg>',
    trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16"/><path d="M9 7V5h6v2"/><path d="M6.5 7l.8 12.5h9.4L17.5 7"/></svg>',
    edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17z"/><path d="M13.5 6.5l3 3"/></svg>'
  };

  var STATUS = {
    ready: { text: '就绪', cls: 'is-ok', icon: 'checkCircle' },
    cooldown: { text: '冷却中', cls: 'is-warn', icon: 'clock' },
    quota_exhausted: { text: '今日额度已用完', cls: 'is-warn', icon: 'minus' },
    disabled: { text: '已停用', cls: 'is-muted', icon: 'minus' }
  };

  var SECURITY_LABELS = { ssl: 'SSL/TLS', starttls: 'STARTTLS', plain: '不加密' };
  var SECURITY_PORTS = { ssl: 465, starttls: 587, plain: 25 };

  var state = {
    tab: 'overview',
    embedded: false,
    data: { overview: null, logs: null, settings: null },
    loading: {},
    errors: {},
    logStatus: '',
    logAccount: '',
    logSession: '',
    logLimit: 100,
    toastTimer: null,
    sheetClose: null,
    armKey: '',
    armTimer: null
  };

  // ----- 小工具 -----
  function $(sel, root) { return (root || document).querySelector(sel); }
  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function el(tag, props) {
    var node = document.createElement(tag);
    var i, k, v;
    if (props) {
      for (k in props) {
        if (!Object.prototype.hasOwnProperty.call(props, k)) continue;
        v = props[k];
        if (v === null || v === undefined || v === false) continue;
        if (k === 'class') node.className = v;
        else if (k === 'text') node.textContent = v;
        else if (k === 'value') node.value = v;
        else if (k === 'checked') node.checked = !!v;
        else if (k === 'dataset') { for (i in v) { if (Object.prototype.hasOwnProperty.call(v, i)) node.dataset[i] = v[i]; } }
        else if (k.indexOf('on') === 0 && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
        else if (k === 'style') { for (i in v) { if (Object.prototype.hasOwnProperty.call(v, i)) node.style[i] = v[i]; } }
        else if (v === true) node.setAttribute(k, '');
        else node.setAttribute(k, String(v));
      }
    }
    for (var a = 2; a < arguments.length; a++) {
      var children = Array.isArray(arguments[a]) ? arguments[a] : [arguments[a]];
      children.forEach(function (c) {
        if (c === null || c === undefined || c === false) return;
        node.appendChild(c.nodeType ? c : document.createTextNode(String(c)));
      });
    }
    return node;
  }

  function icon(name) {
    var wrap = document.createElement('span');
    wrap.innerHTML = ICONS[name] || ICONS.info;
    return wrap.firstChild;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function isEmbedded() {
    try { return window.parent !== window; } catch (e) { return true; }
  }

  // 独立页面：在新标签页打开当前飞牛统一网关地址（如 https://<NAS>/app/mail-gateway/#/accounts），
  // 飞牛网关会校验同一浏览器的飞牛登录态，所以不需要端口、也不需要应用访问令牌。
  function openStandalone() {
    var url = location.origin + BASE + (location.hash || ('#/' + state.tab));
    var a = document.createElement('a');
    a.href = url;
    a.target = '_blank';
    a.rel = 'noopener';
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function api(path, options) {
    var opts = Object.assign({ method: 'GET', headers: { 'Accept': 'application/json' } }, options || {});
    if (opts.body !== undefined && typeof opts.body !== 'string') {
      opts.body = JSON.stringify(opts.body);
      opts.headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers);
    }
    return fetch(BASE + 'api/' + path, opts).then(function (res) {
      return res.json().catch(function () { return { ok: false, message: '服务器返回异常（HTTP ' + res.status + '）' }; })
        .then(function (body) {
          if (!res.ok || !body || body.ok === false) {
            var msg = (body && (body.message || body.error)) || ('请求失败（HTTP ' + res.status + '）');
            var err = new Error(msg);
            err.status = res.status;
            err.body = body || {};
            throw err;
          }
          return body;
        });
    });
  }

  // ----- 时间 / 格式化 -----
  function fmtTime(ts) {
    ts = Number(ts || 0);
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }
  function fmtShort(ts) {
    ts = Number(ts || 0);
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    return pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
  }
  function whenText(ts) {
    ts = Number(ts || 0);
    if (!ts) return '从未';
    var diff = Math.floor(Date.now() / 1000) - ts;
    if (diff < 60) return '刚刚';
    if (diff < 3600) return Math.floor(diff / 60) + ' 分钟前';
    if (diff < 86400) return Math.floor(diff / 3600) + ' 小时前';
    return fmtShort(ts);
  }
  function pct(ok, total) {
    if (!total) return '—';
    return Math.round((ok / total) * 100) + '%';
  }
  function maskAddr(addr) {
    addr = String(addr || '');
    var at = addr.indexOf('@');
    if (at <= 0) return addr;
    return addr.slice(0, 1) + '***' + addr.slice(at);
  }
  function addrListText(list) {
    list = list || [];
    if (!list.length) return '（无）';
    var head = list[0];
    return list.length > 1 ? head + ' 等 ' + list.length + ' 人' : head;
  }

  function toast(message, kind, ms) {
    var node = $('#toast');
    clear(node);
    var ic = kind === 'bad' ? 'alert' : (kind === 'ok' ? 'checkCircle' : 'info');
    node.appendChild(icon(ic));
    node.appendChild(el('span', { text: message }));
    node.className = 'toast' + (kind ? ' is-' + kind : '');
    node.hidden = false;
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { node.hidden = true; }, ms || 3500);
  }

  function copyText(text, btn) {
    function done() {
      if (btn) {
        var old = btn.textContent;
        btn.textContent = '已复制';
        setTimeout(function () { btn.textContent = old; }, 1500);
      }
    }
    function fallback() {
      var ta = el('textarea', { value: text, style: { position: 'fixed', top: '-1000px', opacity: '0' } });
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      try { document.execCommand('copy'); done(); } catch (e) { toast('复制失败，请手动选择文本复制', 'bad'); }
      ta.remove();
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, fallback);
    } else {
      fallback();
    }
  }

  function codeBlock(text, copyLabel) {
    var wrap = el('div', { class: 'code-block' });
    wrap.appendChild(el('pre', { text: text }));
    var btn = el('button', { class: 'btn btn--tinted btn--small copy-btn', type: 'button', 'aria-label': '复制' }, copyLabel || '复制');
    btn.addEventListener('click', function () { copyText(text, btn); });
    wrap.appendChild(btn);
    return wrap;
  }

  // ----- 导航 -----
  function tabFromHash() {
    var h = (location.hash || '').replace(/^#\/?/, '');
    return TABS.indexOf(h) >= 0 ? h : 'overview';
  }

  function switchTab(tab) {
    if (TABS.indexOf(tab) < 0) tab = 'overview';
    state.tab = tab;
    if (location.hash !== '#/' + tab) {
      try { history.replaceState(null, '', '#/' + tab); } catch (e) { /* ignore */ }
    }
    document.querySelectorAll('[data-tab]').forEach(function (b) {
      if (b.getAttribute('aria-current')) {
        if (b.dataset.tab === tab) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
      }
    });
    $('#page-title').textContent = TITLES[tab];
    $('#page-sub').textContent = SUBS[tab];
    loadTab(tab, false);
  }

  function renderShell() {
    var side = $('#nav-sidebar');
    var bar = $('#nav-tabbar');
    clear(side);
    clear(bar);
    TABS.forEach(function (t) {
      side.appendChild(el('button', { class: 'sidebar-item', type: 'button', dataset: { tab: t }, onclick: function () { switchTab(t); } },
        icon(t), el('span', { text: TITLES[t] })));
      bar.appendChild(el('button', { class: 'tab', type: 'button', dataset: { tab: t }, onclick: function () { switchTab(t); } },
        icon(t), TITLES[t]));
    });
    var actions = $('#toolbar-actions');
    clear(actions);
    actions.appendChild(el('button', { class: 'btn btn--tinted btn--compact', type: 'button', 'aria-label': '刷新', onclick: function () { loadTab(state.tab, false, true); } },
      icon('refresh'), el('span', { class: 'btn-label', text: '刷新' })));
    actions.appendChild(el('button', { class: 'btn btn--tinted btn--compact', type: 'button', 'aria-label': '独立页面打开', onclick: openStandalone },
      icon('external'), el('span', { class: 'btn-label', text: '独立页面打开' })));
  }

  function updateSidebarFoot() {
    var foot = $('#sidebar-foot');
    clear(foot);
    var ov = state.data.overview;
    var ver = (ov && ov.version) || '1.0.0';
    var verNode = el('span', { class: 'brand-sub' });
    verNode.style.display = 'block';
    verNode.textContent = '版本 ' + ver + ' · ' + (state.embedded ? '飞牛 Web 弹窗' : '独立页面');
    foot.appendChild(verNode);
    if (ov) {
      var t = el('span', { class: 'brand-sub' });
      t.style.display = 'block';
      t.textContent = ov.server && ov.server.time ? '服务器时间 ' + ov.server.time : '';
      foot.appendChild(t);
    }
  }

  // ----- 加载 -----
  function loadTab(tab, silent, force) {
    if (state.loading[tab] && !force) return Promise.resolve();
    state.loading[tab] = true;
    if (!silent && !state.data[tab]) renderView();
    var job;
    if (tab === 'overview') {
      job = api('overview').then(function (d) { state.data.overview = d; });
    } else if (tab === 'sessions') {
      job = api('sessions').then(function (d) { state.data.sessions = d.sessions || []; });
    } else if (tab === 'accounts') {
      job = api('overview').then(function (d) { state.data.overview = d; });
    } else if (tab === 'logs') {
      job = Promise.all([
        api('logs?limit=' + state.logLimit + '&status=' + encodeURIComponent(state.logStatus) + '&account=' + encodeURIComponent(state.logAccount) + '&session=' + encodeURIComponent(state.logSession))
          .then(function (d) { state.data.logs = d.logs || []; }),
        api('overview').then(function (d) { state.data.overview = d; }),
        api('sessions').then(function (d) { state.data.sessions = d.sessions || []; })
      ]);
    } else if (tab === 'api') {
      job = Promise.all([
        api('overview').then(function (d) { state.data.overview = d; }),
        api('settings').then(function (d) { state.data.settings = d; }),
        api('agent-keys').then(function (d) { state.data.agentKeys = d; })
      ]).then(function () { state.data.apiLoaded = true; });
    } else if (tab === 'settings') {
      job = api('settings').then(function (d) { state.data.settings = d; });
    } else {
      job = api('overview').then(function (d) { state.data.overview = d; });
    }
    job.then(function () {
      state.loading[tab] = false;
      state.errors[tab] = '';
      if (state.tab === tab) { renderView(); updateSidebarFoot(); }
    }, function (err) {
      state.loading[tab] = false;
      state.errors[tab] = err.message || '加载失败';
      if (state.tab === tab) renderView();
    });
    return job;
  }

  function errorBlock(message, onRetry) {
    return el('div', { class: 'empty' }, icon('alert'),
      el('div', { class: 'empty-title', text: '加载失败' }),
      el('div', { class: 't-footnote', text: message }),
      el('button', { class: 'btn btn--tinted', type: 'button', onclick: onRetry }, '重试'));
  }

  function renderView() {
    var view = document.getElementById('view');
    if (state.errors[state.tab] && !(state.tab === 'overview' && state.data.overview)) {
      clear(view);
      view.appendChild(errorBlock(state.errors[state.tab], function () { loadTab(state.tab, false, true); }));
      return;
    }
    if (state.tab === 'overview') return renderOverview(view);
    if (state.tab === 'sessions') return renderSessions(view);
    if (state.tab === 'accounts') return renderAccounts(view);
    if (state.tab === 'logs') return renderLogs(view);
    if (state.tab === 'api') return renderApi(view);
    if (state.tab === 'settings') return renderSettings(view);
  }

  // ----- 通用片段 -----
  function badge(kind, text, iconName) {
    return el('span', { class: 'badge is-' + kind }, iconName ? icon(iconName) : null, el('span', { text: text }));
  }

  function statusBadge(status) {
    var s = STATUS[status] || STATUS.ready;
    return badge(s.cls.replace('is-', ''), s.text, s.icon);
  }

  function sectionHead(title, action) {
    return el('div', { class: 'section-head' }, el('h2', { class: 't-headline', text: title }), action || null);
  }

  function logBadge(rec) {
    return rec.ok ? badge('ok', '成功', 'checkCircle') : badge('bad', '失败', 'alert');
  }

  function logRow(rec) {
    var sub = fmtTime(rec.ts) + ' · ' + maskAddr(rec.from || '—') + ' → ' + addrListText(rec.to) + (rec.session ? ' · 会话 ' + (rec.session.display_name || rec.session.name || '') : '') + (rec.source === 'smtp' ? ' · SMTP 收信' : '');
    var right = el('div', { class: 'row-end' },
      logBadge(rec),
      el('span', { class: 't-caption-1 t-secondary', text: rec.ok ? ('耗时 ' + rec.duration_ms + ' ms') : (rec.duration_ms + ' ms') }));
    var main = el('div', { class: 'row-main' },
      el('div', { class: 'row-title', text: rec.subject || '（无主题）' }),
      el('div', { class: 'row-sub', text: sub }));
    if (rec.mode === 'auto' && (rec.attempts || []).length > 1) {
      main.appendChild(el('div', { class: 'row-sub', text: '自动均衡 · 尝试了 ' + rec.attempts.length + ' 个账号' }));
    }
    if (!rec.ok && rec.error) {
      main.appendChild(el('div', { class: 'row-sub t-bad', text: rec.error }));
    }
    return el('div', { class: 'result-row' }, main, right);
  }

  function emptyBlock(iconName, title, desc, btn) {
    return el('div', { class: 'empty' }, icon(iconName),
      el('div', { class: 'empty-title', text: title }),
      desc ? el('div', { class: 't-footnote', text: desc }) : null,
      btn || null);
  }

  // ----- 概览 -----
  function renderOverview(view) {
    clear(view);
    var ov = state.data.overview;
    if (!ov) {
      view.appendChild(el('div', { class: 'skeleton skeleton--card' }));
      return;
    }
    var s = ov.summary;
    var apiInfo = ov.api || {};
    var apiText = apiInfo.running
      ? '运行中 · ' + apiInfo.bind + ':' + apiInfo.port
      : (apiInfo.preview ? '本地预览模式未启动（部署到飞牛后按设置监听）' : (!apiInfo.enabled ? '未开启（可在「设置」里打开）' : ('启动失败：' + (apiInfo.error || '未知原因'))));

    var grid = el('div', { class: 'stat-grid' },
      el('div', { class: 'stat-card' },
        el('span', { class: 'stat-label', text: '今日成功' }),
        el('span', { class: 'stat-value', text: String(s.today_ok) }),
        el('span', { class: 'stat-hint', text: '今日失败 ' + s.today_failed + ' 次' })),
      el('div', { class: 'stat-card' },
        el('span', { class: 'stat-label', text: '可用账号' }),
        el('span', { class: 'stat-value', text: s.accounts_ready + ' / ' + s.accounts_enabled }),
        el('span', { class: 'stat-hint', text: '共 ' + s.accounts_total + ' 个账号' })),
      el('div', { class: 'stat-card' },
        el('span', { class: 'stat-label', text: '已知剩余额度' }),
        el('span', { class: 'stat-value', text: s.has_known_limits ? String(s.known_remaining) : '—' }),
        el('span', { class: 'stat-hint', text: s.has_known_limits ? '按账号日额度统计' : '未设置日额度' })),
      el('div', { class: 'stat-card' },
        el('span', { class: 'stat-label', text: '累计请求' }),
        el('span', { class: 'stat-value', text: String(s.requests) }),
        el('span', { class: 'stat-hint', text: '成功 ' + s.ok + ' · 失败 ' + s.failed }))
    );
    view.appendChild(grid);

    // API 状态
    var smtpInfo = ov.smtp || {};
    var smtpText = smtpInfo.running
      ? '运行中 · ' + smtpInfo.bind + ':' + smtpInfo.port + ' · 用户名=会话标识，密码=会话专属密钥'
      : (smtpInfo.preview ? '本地预览模式未启动（部署到飞牛后按设置监听）' : (!smtpInfo.enabled ? '未开启（可在「设置」里打开）' : ('启动失败：' + (smtpInfo.error || '未知原因'))));
    var smtpBadge = smtpInfo.running ? badge('ok', '运行中', 'checkCircle') : (smtpInfo.preview ? badge('muted', '预览模式', 'minus') : (smtpInfo.enabled ? badge('bad', '未运行', 'alert') : badge('muted', '未开启', 'minus')));
    var apiCard = el('div', { class: 'card' },
      el('div', { class: 'list-row', style: { padding: '4px 0' } },
        el('div', { class: 'row-label' },
          el('span', { class: 't-headline', text: '发信 API' }),
          el('small', { text: apiText })),
        apiInfo.running ? badge('ok', '运行中', 'checkCircle') : (apiInfo.preview ? badge('muted', '预览模式', 'minus') : (apiInfo.enabled ? badge('bad', '未运行', 'alert') : badge('muted', '未开启', 'minus')))),
      el('div', { class: 'list-row', style: { padding: '4px 0' } },
        el('div', { class: 'row-label' },
          el('span', { class: 't-headline', text: 'SMTP 收信（邮箱式）' }),
          el('small', { text: smtpText })),
        smtpBadge),
      el('div', { class: 'list-row', style: { padding: '4px 0' } },
        el('div', { class: 'row-label' },
          el('span', { class: 't-headline', text: '管理界面' }),
          el('small', { text: '飞牛统一网关 /app/mail-gateway · 不占端口 · 由飞牛校验登录态' })),
        badge('info', '飞牛网关', 'checkCircle'))
    );
    view.appendChild(apiCard);

    if (!ov.accounts.length) {
      view.appendChild(el('div', { class: 'hint-card' }, icon('info'),
        el('div', null,
          el('strong', { text: '还没有邮箱账号。' }),
          '先添加至少一个公共邮箱（例如 163 邮箱的 SMTP 服务器 smtp.163.com、授权码、每日额度），之后就能通过发信 API 自动均衡地从这些邮箱发出邮件。'),
        null));
      view.appendChild(el('button', { class: 'btn btn--prominent', type: 'button', onclick: function () { switchTab('accounts'); } }, icon('plus'), '添加邮箱账号'));
      return;
    }

    // 账号状态
    view.appendChild(sectionHead('账号状态', el('button', { class: 'btn btn--plain btn--small', type: 'button', onclick: function () { switchTab('accounts'); } }, '管理账号')));
    var list = el('div', { class: 'list' });
    ov.accounts.forEach(function (a) {
      var st = a.stats;
      var limitText = a.daily_limit > 0 ? st.today_ok + ' / ' + a.daily_limit : st.today_ok + ' / 不限';
      var rowMain = el('div', { class: 'row-main' },
        el('div', { class: 'row-title', text: a.name }),
        el('div', { class: 'row-sub', text: a.email }),
        a.daily_limit > 0 ? progressBar(st.today_ok, a.daily_limit) : null,
        el('div', { class: 'row-sub', text: '今日 ' + limitText + ' · 成功率 ' + pct(st.ok, st.ok + st.failed) }));
      var row = el('button', { class: 'list-row', type: 'button', style: { alignItems: 'flex-start' }, onclick: function () { switchTab('accounts'); } },
        rowMain, el('div', { class: 'row-end' }, statusBadge(a.status)));
      list.appendChild(row);
    });
    view.appendChild(list);

    // 最近发送
    view.appendChild(sectionHead('最近发送', el('button', { class: 'btn btn--plain btn--small', type: 'button', onclick: function () { switchTab('logs'); } }, '全部记录')));
    if (!ov.recent || !ov.recent.length) {
      view.appendChild(emptyBlock('send', '还没有发送记录', '通过发信 API 或在「账号」页点「测试发送」后，这里会出现最近的结果。'));
    } else {
      var recent = el('div', { class: 'list' });
      ov.recent.slice(0, 8).forEach(function (rec) { recent.appendChild(logRow(rec)); });
      view.appendChild(recent);
    }
  }

  function progressBar(used, limit) {
    var ratio = limit > 0 ? Math.min(1, Math.max(0, used / limit)) : 0;
    var cls = ratio >= 1 ? 'is-full' : (ratio >= 0.8 ? 'is-warn' : '');
    var fill = el('span', { class: cls });
    fill.style.width = Math.round(ratio * 100) + '%';
    return el('div', { class: 'progress', role: 'presentation' }, fill);
  }

  // ----- 账号 -----
  function renderAccounts(view) {
    clear(view);
    var ov = state.data.overview;
    if (!ov) {
      view.appendChild(el('div', { class: 'skeleton skeleton--card' }));
      return;
    }
    view.appendChild(sectionHead('发件账号（' + ov.accounts.length + '）',
      el('button', { class: 'btn btn--prominent btn--small', type: 'button', onclick: function () { openAccountSheet(null); } }, icon('plus'), '添加账号')));

    if (!ov.accounts.length) {
      view.appendChild(emptyBlock('accounts', '还没有账号', '添加公共邮箱的 SMTP 配置和授权码。填了「每日额度」会按剩余额度加权均衡；不填则按账号交替轮询。',
        el('button', { class: 'btn btn--prominent', type: 'button', onclick: function () { openAccountSheet(null); } }, icon('plus'), '添加第一个账号')));
      return;
    }

    ov.accounts.forEach(function (a) { view.appendChild(accountCard(a)); });

    view.appendChild(el('p', { class: 'form-hint', text: '提示：公共邮箱的授权码一般有有效期（如 163 为 180 天），过期后在本页「编辑」里粘贴新授权码即可，原账号 ID 和统计会保留。' }));
  }

  function accountCard(a) {
    var st = a.stats;
    var initial = (a.name || a.email || '?').trim().charAt(0).toUpperCase();
    var head = el('div', { class: 'acct-head' },
      el('span', { class: 'acct-avatar', 'aria-hidden': 'true', text: initial }),
      el('div', { class: 'acct-main' },
        el('div', { class: 'acct-name' }, el('span', { text: a.name }), statusBadge(a.status)),
        el('div', { class: 'acct-email', text: a.email }),
        el('div', { class: 'acct-meta', text: a.smtp_host + ':' + a.smtp_port + ' · ' + (SECURITY_LABELS[a.security] || a.security) + ' · ' + (a.has_password ? '授权码已保存' : '未填授权码') + (a.remark ? ' · ' + a.remark : '') })));

    var body = [head];
    if (a.daily_limit > 0) body.push(progressBar(st.today_ok, a.daily_limit));
    body.push(el('div', { class: 'acct-stats' },
      el('span', null, '今日 ', el('strong', { text: String(st.today_ok) }), a.daily_limit > 0 ? ' / ' + a.daily_limit : ' / 不限'),
      el('span', null, '累计成功 ', el('strong', { text: String(st.ok) })),
      el('span', null, '失败 ', el('strong', { text: String(st.failed) })),
      el('span', null, '成功率 ', el('strong', { text: pct(st.ok, st.ok + st.failed) })),
      el('span', null, '最近使用 ', el('strong', { text: whenText(st.last_used_at) }))));

    if (st.last_error) {
      body.push(el('div', { class: 'acct-error', text: '最近错误（' + fmtShort(st.last_error_at) + '）：' + st.last_error }));
    }

    var delBtn = el('button', { class: 'btn btn--danger btn--small', type: 'button' }, icon('trash'), '删除');
    delBtn.addEventListener('click', function () {
      armAction(delBtn, 'account:' + a.id, '删除', function () {
        api('accounts/' + encodeURIComponent(a.id), { method: 'DELETE' }).then(function () {
          toast('已删除账号「' + a.name + '」', 'ok');
          loadTab('accounts', false, true);
        }, function (err) { toast(err.message, 'bad'); });
      });
    });
    var toggle = el('button', {
      class: 'switch', type: 'button', role: 'switch', 'aria-checked': a.enabled ? 'true' : 'false', 'aria-label': (a.enabled ? '停用' : '启用') + '账号 ' + a.name,
      onclick: function () {
        var next = !a.enabled;
        api('accounts/' + encodeURIComponent(a.id), { method: 'POST', body: { enabled: next } }).then(function () {
          toast(next ? '已启用「' + a.name + '」' : '已停用「' + a.name + '」', 'ok');
          loadTab('accounts', false, true);
        }, function (err) { toast(err.message, 'bad'); });
      }
    });

    var actions = el('div', { class: 'acct-actions' },
      el('button', { class: 'btn btn--tinted btn--small', type: 'button', onclick: function () { openTestSheet(a); } }, icon('send'), '测试发送'),
      el('button', { class: 'btn btn--plain btn--small', type: 'button', onclick: function () { openAccountSheet(a); } }, icon('edit'), '编辑'),
      el('span', { style: { flex: '1 1 auto' } }),
      toggle, delBtn);
    body.push(actions);

    return el('div', { class: 'acct-card' }, body);
  }

  function armAction(btn, key, idleLabel, onConfirm, confirmLabel, idleIcon) {
    confirmLabel = confirmLabel || '确认删除';
    idleIcon = idleIcon || 'trash';
    if (state.armKey === key) {
      state.armKey = '';
      if (state.armTimer) { clearTimeout(state.armTimer); state.armTimer = null; }
      btn.classList.remove('is-armed');
      onConfirm();
      return;
    }
    state.armKey = key;
    if (state.armTimer) clearTimeout(state.armTimer);
    btn.innerHTML = '';
    btn.appendChild(icon('alert'));
    btn.appendChild(el('span', { class: 'arm-label', text: confirmLabel }));
    btn.style.color = 'var(--bad-text)';
    state.armTimer = setTimeout(function () {
      state.armKey = '';
      btn.innerHTML = '';
      btn.appendChild(icon(idleIcon));
      btn.appendChild(el('span', { text: idleLabel }));
      btn.style.color = '';
    }, 3500);
  }

  // ----- 会话（接入方：每个会话一个专属 mgw_ 发信密钥） -----
  function renderSessions(view) {
    clear(view);
    var list = state.data.sessions;
    if (!list) {
      view.appendChild(el('div', { class: 'skeleton skeleton--card' }));
      return;
    }
    view.appendChild(sectionHead('会话（' + list.length + '）',
      el('button', { class: 'btn btn--prominent btn--small', type: 'button', onclick: function () { openSessionSheet(null); } }, icon('plus'), '新建会话')));
    view.appendChild(el('div', { class: 'card' },
      el('p', { class: 't-subhead', style: { margin: '0 0 6px' }, text: '每个会话代表一个接入方（如 BetterGI、Epic 领取）。会话有专属的 mgw_ 发信密钥：调用 /api/v1/send 时放在 X-API-Key 请求头里，统计和发送记录都按会话归属。' }),
      el('p', { class: 't-footnote t-secondary', style: { margin: '0' }, text: '同一会话里的多个脚本或定时任务共用一个密钥；停用会话等同于停用它的密钥，轮换后旧密钥立即失效。原生 BetterGI 等只支持 SMTP 发信的工具也能用它：SMTP 用户名填会话标识、密码填专属密钥（端口与填法见「接入」页）。' })));

    if (!list.length) {
      view.appendChild(emptyBlock('sessions', '还没有会话', '新建第一个会话（例如 bettergi、epic-claimer），把专属密钥填到 Webhook Hub 的「邮件网关」通知渠道或自己的脚本里。',
        el('button', { class: 'btn btn--prominent', type: 'button', onclick: function () { openSessionSheet(null); } }, icon('plus'), '新建第一个会话')));
      return;
    }
    list.forEach(function (s) { view.appendChild(sessionCard(s)); });
  }

  function sessionCard(s) {
    var st = s.stats || {};
    var total = (st.ok || 0) + (st.failed || 0);
    var label = s.display_name || s.name;
    var initial = String(label || '?').trim().charAt(0).toUpperCase();
    var head = el('div', { class: 'acct-head' },
      el('span', { class: 'acct-avatar', 'aria-hidden': 'true', text: initial }),
      el('div', { class: 'acct-main' },
        el('div', { class: 'acct-name' },
          el('span', { text: label }),
          s.enabled ? badge('ok', '启用中', 'checkCircle') : badge('muted', '已停用', 'minus'),
          el('span', { class: 'inline-code', text: s.name })),
        el('div', { class: 'acct-meta', text: '创建于 ' + fmtTime(s.created_at) + (s.remark ? ' · ' + s.remark : '') })));

    var body = [head];
    if (s.key_available) {
      var copyBtn = el('button', { class: 'btn btn--tinted btn--small', type: 'button', 'aria-label': '复制会话 ' + label + ' 的密钥' }, icon('copy'), '复制密钥');
      copyBtn.addEventListener('click', function () { copyText(s.key, copyBtn); });
      body.push(el('div', { class: 'sess-key' },
        el('span', { class: 'sess-key-label', text: '专属密钥' }),
        el('code', { class: 'sess-key-value', text: s.key }),
        copyBtn));
    } else {
      body.push(el('div', { class: 'sess-key-hint', text: '专属密钥 ' + (s.key_prefix || '（未知前缀）') + ' · 旧密钥只存过哈希，无法再次查看明文；点「轮换密钥」生成可复制的新密钥（旧密钥随即失效）。' }));
    }
    body.push(el('div', { class: 'sess-smtp' },
      'SMTP 登录：用户名 ',
      el('code', { class: 'inline-code', text: s.name }),
      ' · 密码 ',
      s.key_available ? '同上方专属密钥' : '同专属密钥（轮换后才有明文）',
      ' · 端口见「设置 / 接入」'));

    body.push(el('div', { class: 'acct-stats' },
      el('span', null, '今日 ', el('strong', { text: String(st.today_ok || 0) }), ' 成功 / ', el('strong', { text: String(st.today_failed || 0) }), ' 失败'),
      el('span', null, '累计成功 ', el('strong', { text: String(st.ok || 0) })),
      el('span', null, '失败 ', el('strong', { text: String(st.failed || 0) })),
      el('span', null, '成功率 ', el('strong', { text: pct(st.ok || 0, total) })),
      el('span', null, '最近使用 ', el('strong', { text: whenText(st.last_used_at) }))));

    var logsBtn = el('button', { class: 'btn btn--plain btn--small', type: 'button', onclick: function () { state.logSession = s.id; state.logLimit = 100; switchTab('logs'); } }, icon('logs'), '查看记录');
    var editBtn = el('button', { class: 'btn btn--plain btn--small', type: 'button', onclick: function () { openSessionSheet(s); } }, icon('edit'), '编辑');
    var rotateBtn = el('button', { class: 'btn btn--tinted btn--small', type: 'button', 'aria-label': '轮换会话 ' + label + ' 的密钥' }, icon('refresh'), '轮换密钥');
    rotateBtn.addEventListener('click', function () {
      armAction(rotateBtn, 'session-rotate:' + s.id, '轮换密钥', function () {
        api('sessions/' + encodeURIComponent(s.id) + '/rotate', { method: 'POST' }).then(function () {
          toast('已轮换「' + label + '」的密钥，旧密钥已失效', 'ok');
          loadTab('sessions', false, true);
        }, function (err) { toast(err.message, 'bad'); });
      }, '确认轮换', 'refresh');
    });
    var delBtn = el('button', { class: 'btn btn--danger btn--small', type: 'button', 'aria-label': '删除会话 ' + label }, icon('trash'), '删除');
    delBtn.addEventListener('click', function () {
      armAction(delBtn, 'session:' + s.id, '删除', function () {
        api('sessions/' + encodeURIComponent(s.id), { method: 'DELETE' }).then(function () {
          toast('已删除会话「' + label + '」', 'ok');
          loadTab('sessions', false, true);
        }, function (err) { toast(err.message, 'bad'); });
      });
    });
    var toggle = el('button', {
      class: 'switch', type: 'button', role: 'switch', 'aria-checked': s.enabled ? 'true' : 'false', 'aria-label': (s.enabled ? '停用' : '启用') + '会话 ' + label,
      onclick: function () {
        var next = !s.enabled;
        api('sessions/' + encodeURIComponent(s.id) + '/toggle', { method: 'POST', body: { enabled: next } }).then(function () {
          toast(next ? '已启用会话「' + label + '」' : '已停用会话「' + label + '」', 'ok');
          loadTab('sessions', false, true);
        }, function (err) { toast(err.message, 'bad'); });
      }
    });
    body.push(el('div', { class: 'acct-actions' }, logsBtn, editBtn, rotateBtn, el('span', { style: { flex: '1 1 auto' } }), toggle, delBtn));
    return el('div', { class: 'acct-card' }, body);
  }

  function openSessionSheet(sess) {
    var editing = !!sess;
    var nameIn = inputEl('ss-name', { value: editing ? sess.name : '', placeholder: '如：bettergi', maxlength: '40' });
    var displayIn = inputEl('ss-display', { value: editing ? sess.display_name : '', placeholder: '如：BetterGI（可选，留空同标识）', maxlength: '60' });
    var remarkIn = inputEl('ss-remark', { value: editing ? sess.remark : '', placeholder: '可选', maxlength: '200' });
    var enabledSw = el('button', { class: 'switch', type: 'button', role: 'switch', 'aria-checked': editing ? (sess.enabled ? 'true' : 'false') : 'true', 'aria-label': '启用该会话' });
    enabledSw.addEventListener('click', function () {
      enabledSw.setAttribute('aria-checked', enabledSw.getAttribute('aria-checked') === 'true' ? 'false' : 'true');
    });
    var errBox = el('div', { class: 'field-error', role: 'alert' });
    var saveBtn = el('button', { class: 'btn btn--prominent', type: 'button' }, editing ? '保存' : '新建会话');
    var body = [
      fieldGroup('会话标识', nameIn, '字母、数字、中划线或下划线，1~40 个字符；调用方的密钥按会话归属统计，标识也用于筛选记录'),
      fieldGroup('显示名称', displayIn, '给人看的名字，如 BetterGI、ClawHunt VM 心跳'),
      fieldGroup('备注', remarkIn, '可选，如用途或负责人'),
      el('div', { class: 'form-static', style: { padding: '12px 0 0' } },
        el('div', { class: 'static-label' }, el('span', { text: '启用该会话' }), el('small', { text: editing ? '停用后它的专属密钥立即失效' : '新建后立即生成一个专属 mgw_ 密钥' })),
        enabledSw),
      errBox
    ];
    saveBtn.addEventListener('click', function () {
      errBox.textContent = '';
      var payload = {
        name: nameIn.value.trim(),
        display_name: displayIn.value.trim(),
        remark: remarkIn.value.trim(),
        enabled: enabledSw.getAttribute('aria-checked') === 'true'
      };
      if (!payload.name) { errBox.textContent = '请填写会话标识'; return; }
      if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$/.test(payload.name)) { errBox.textContent = '会话标识只能由字母、数字、中划线和下划线组成（1~40 个字符，字母或数字开头）'; return; }
      saveBtn.disabled = true;
      var req = editing
        ? api('sessions/' + encodeURIComponent(sess.id), { method: 'POST', body: payload })
        : api('sessions', { method: 'POST', body: payload });
      req.then(function (res) {
        closeSheet();
        toast(editing ? '已保存会话「' + (res.item.display_name || res.item.name) + '」' : '已新建会话「' + (res.item.display_name || res.item.name) + '」并生成专属密钥', 'ok');
        state.data.sessions = null;
        loadTab('sessions', false, true);
      }, function (err) {
        saveBtn.disabled = false;
        errBox.textContent = err.message || '保存失败';
      });
    });
    openSheet(editing ? '编辑会话' : '新建会话', body, [el('button', { class: 'btn btn--plain', type: 'button', onclick: closeSheet }, '取消'), saveBtn]);
  }

  // ----- 弹层 -----
  function openSheet(title, bodyNodes, footNodes) {
    closeSheet();
    var root = document.getElementById('sheet-root');
    clear(root);
    var backdrop = el('div', { class: 'sheet-backdrop', role: 'presentation' });
    var sheet = el('div', { class: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': title });
    var head = el('div', { class: 'sheet-head' },
      el('span', { class: 'sheet-title', text: title }),
      el('button', { class: 'btn btn--plain btn--small', type: 'button', onclick: closeSheet }, '关闭'));
    var body = el('div', { class: 'sheet-body' }, bodyNodes || []);
    var foot = footNodes && footNodes.length ? el('div', { class: 'sheet-foot' }, footNodes) : null;
    sheet.appendChild(head);
    sheet.appendChild(body);
    if (foot) sheet.appendChild(foot);
    backdrop.appendChild(sheet);
    backdrop.addEventListener('click', function (e) { if (e.target === backdrop) closeSheet(); });
    root.appendChild(backdrop);
    state.sheetClose = closeSheet;
    var first = sheet.querySelector('input, textarea, select, button');
    if (first) { try { first.focus(); } catch (e) { /* ignore */ } }
    return { body: body, foot: foot, close: closeSheet };
  }

  function closeSheet() {
    var root = document.getElementById('sheet-root');
    if (!root) return;
    clear(root);
    state.sheetClose = null;
  }

  function fieldGroup(label, input, hint) {
    return el('div', { class: 'field-group' },
      el('label', { class: 'field-label', for: input.id, text: label }),
      input,
      hint ? el('div', { class: 'field-hint', text: hint }) : null);
  }

  function inputEl(id, props) {
    return el('input', Object.assign({ class: 'field', id: id, type: 'text', autocomplete: 'off', spellcheck: 'false' }, props || {}));
  }

  // --- 账号新增 / 编辑弹层 ---
  function openAccountSheet(acc) {
    var editing = !!acc;
    var sec = editing ? acc.security : 'ssl';
    var nameIn = inputEl('f-name', { value: editing ? acc.name : '', placeholder: '如：163 主号' });
    var emailIn = inputEl('f-email', { value: editing ? acc.email : '', placeholder: 'you@163.com', type: 'email' });
    var pwdIn = inputEl('f-password', { value: '', type: 'password', placeholder: editing && acc.has_password ? '已保存，留空表示不修改' : '邮箱授权码 / 客户端专用密码' });
    var hostIn = inputEl('f-host', { value: editing ? acc.smtp_host : 'smtp.163.com', placeholder: 'smtp.163.com' });
    var portIn = inputEl('f-port', { value: String(editing ? acc.smtp_port : 465), inputmode: 'numeric' });
    var userIn = inputEl('f-user', { value: editing ? acc.username : '', placeholder: '默认与发件邮箱相同' });
    var fromNameIn = inputEl('f-fromname', { value: editing ? acc.from_name : '', placeholder: '可选，如：系统通知' });
    var limitIn = inputEl('f-limit', { value: String(editing ? acc.daily_limit : 0), inputmode: 'numeric' });
    var remarkIn = inputEl('f-remark', { value: editing ? acc.remark : '', placeholder: '可选' });
    var enabledSw = el('button', { class: 'switch', type: 'button', role: 'switch', 'aria-checked': editing ? (acc.enabled ? 'true' : 'false') : 'true', 'aria-label': '启用该账号' });
    enabledSw.addEventListener('click', function () {
      enabledSw.setAttribute('aria-checked', enabledSw.getAttribute('aria-checked') === 'true' ? 'false' : 'true');
    });

    var seg = el('div', { class: 'segmented', role: 'group', 'aria-label': '加密方式' });
    Object.keys(SECURITY_LABELS).forEach(function (key) {
      var b = el('button', { type: 'button', 'aria-pressed': sec === key ? 'true' : 'false', text: SECURITY_LABELS[key] });
      b.addEventListener('click', function () {
        var oldDefault = SECURITY_PORTS[sec];
        var portChanged = Number(portIn.value) !== oldDefault;
        sec = key;
        seg.querySelectorAll('button').forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
        if (!portChanged) portIn.value = String(SECURITY_PORTS[key]);
      });
      seg.appendChild(b);
    });

    var errBox = el('div', { class: 'field-error', role: 'alert' });
    var saveBtn = el('button', { class: 'btn btn--prominent', type: 'button' }, '保存');
    var cancelBtn = el('button', { class: 'btn btn--plain', type: 'button', onclick: closeSheet }, '取消');

    var body = [
      fieldGroup('账号名称', nameIn, '用于在记录和指定发件时识别，可留空（默认取邮箱前缀）'),
      fieldGroup('发件邮箱地址', emailIn, '必须是这个邮箱的完整地址，From 会使用它（公共邮箱要求与登录账号一致）'),
      fieldGroup('授权码 / 客户端专用密码', pwdIn, editing ? '留空表示保持原授权码不变' : '从邮箱设置里生成，例如 163 的「授权码」'),
      el('div', { class: 'field-row-2' },
        fieldGroup('SMTP 服务器', hostIn, '如 smtp.163.com / smtp.qq.com'),
        fieldGroup('端口', portIn, '465 / 587 / 25')),
      fieldGroup('加密方式', seg, '465 一般选 SSL/TLS；587 选 STARTTLS'),
      el('div', { class: 'field-row-2' },
        fieldGroup('SMTP 用户名', userIn, '默认同上方的发件邮箱'),
        fieldGroup('每日额度', limitIn, '0 = 不知道 / 不限制；填写后按剩余额度加权')),
      el('div', { class: 'field-row-2' },
        fieldGroup('发件人显示名', fromNameIn, '可选，显示在收件人看到的名字'),
        fieldGroup('备注', remarkIn, '可选')),
      el('div', { class: 'form-static', style: { padding: '12px 0 0' } },
        el('div', { class: 'static-label' }, el('span', { text: '启用该账号' }), el('small', { text: '停用后自动均衡不会再选它' })),
        enabledSw),
      errBox
    ];

    saveBtn.addEventListener('click', function () {
      errBox.textContent = '';
      var payload = {
        name: nameIn.value.trim(),
        email: emailIn.value.trim(),
        smtp_host: hostIn.value.trim(),
        smtp_port: Number(portIn.value),
        security: sec,
        username: userIn.value.trim(),
        from_name: fromNameIn.value.trim(),
        daily_limit: Number(limitIn.value || 0),
        remark: remarkIn.value.trim(),
        enabled: enabledSw.getAttribute('aria-checked') === 'true'
      };
      if (pwdIn.value.trim()) payload.password = pwdIn.value.trim();
      if (!editing && !payload.password) { errBox.textContent = '请填写授权码'; return; }
      if (!payload.email || payload.email.indexOf('@') < 1) { errBox.textContent = '请填写正确的发件邮箱地址'; return; }
      if (!payload.smtp_host) { errBox.textContent = '请填写 SMTP 服务器'; return; }
      if (!payload.smtp_port || payload.smtp_port < 1 || payload.smtp_port > 65535) { errBox.textContent = '端口应在 1 ~ 65535 之间'; return; }
      if (!isFinite(payload.daily_limit) || payload.daily_limit < 0) { errBox.textContent = '每日额度应为不小于 0 的整数'; return; }
      saveBtn.disabled = true;
      var req = editing
        ? api('accounts/' + encodeURIComponent(acc.id), { method: 'POST', body: payload })
        : api('accounts', { method: 'POST', body: payload });
      req.then(function () {
        closeSheet();
        toast(editing ? '已保存「' + payload.name + '」' : '已添加账号「' + (payload.name || payload.email) + '」', 'ok');
        loadTab('accounts', false, true);
      }, function (err) {
        saveBtn.disabled = false;
        errBox.textContent = err.message || '保存失败';
      });
    });

    openSheet(editing ? '编辑账号' : '添加邮箱账号', body, [cancelBtn, saveBtn]);
  }

  // --- 测试发送弹层 ---
  function openTestSheet(acc) {
    var toIn = inputEl('t-to', { placeholder: '收件邮箱，如 you@qq.com', type: 'email' });
    var result = el('div', { class: 'field-hint', role: 'status' });
    var sendBtn = el('button', { class: 'btn btn--prominent', type: 'button' }, icon('send'), '发送测试');
    var body = [
      el('div', { class: 'field-hint', style: { marginTop: '0', marginBottom: '12px' } },
        '使用账号「' + acc.name + '」(' + acc.email + ') 发一封测试邮件，会真实消耗该账号的发送额度。'),
      fieldGroup('收件邮箱', toIn, ''),
      result
    ];
    sendBtn.addEventListener('click', function () {
      var to = toIn.value.trim();
      if (!to) { result.textContent = '请填写收件邮箱'; result.className = 'field-error'; return; }
      sendBtn.disabled = true;
      result.className = 'field-hint';
      result.textContent = '正在发送…';
      api('accounts/' + encodeURIComponent(acc.id) + '/test', { method: 'POST', body: { to: to } }).then(function (res) {
        sendBtn.disabled = false;
        result.className = 'field-hint t-ok';
        result.textContent = '已发送：' + res.account.email + ' → ' + to + '（耗时 ' + res.attempts[0].ms + ' ms）';
        toast('测试邮件已发送', 'ok');
        loadTab('accounts', true, true);
      }, function (err) {
        sendBtn.disabled = false;
        result.className = 'field-error';
        result.textContent = err.message || '发送失败';
      });
    });
    openSheet('测试发送 · ' + acc.name, body, [el('button', { class: 'btn btn--plain', type: 'button', onclick: closeSheet }, '关闭'), sendBtn]);
  }

  // ----- 记录 -----
  function renderLogs(view) {
    clear(view);
    var ov = state.data.overview;
    var accounts = (ov && ov.accounts) || [];
    var logs = state.data.logs;

    var seg = el('div', { class: 'segmented', role: 'group', 'aria-label': '按状态筛选' });
    [['', '全部'], ['ok', '成功'], ['failed', '失败']].forEach(function (pair) {
      var b = el('button', { type: 'button', 'aria-pressed': state.logStatus === pair[0] ? 'true' : 'false', text: pair[1] });
      b.addEventListener('click', function () { state.logStatus = pair[0]; state.logLimit = 100; loadTab('logs', false, true); });
      seg.appendChild(b);
    });
    view.appendChild(seg);

    var sel = el('select', { class: 'field', id: 'log-account', 'aria-label': '按账号筛选', style: { marginBottom: '16px' } },
      el('option', { value: '', text: '全部账号' }),
      accounts.map(function (a) { return el('option', { value: a.id, text: a.name + ' · ' + a.email, selected: state.logAccount === a.id }); }));
    sel.addEventListener('change', function () { state.logAccount = sel.value; state.logLimit = 100; loadTab('logs', false, true); });
    view.appendChild(sel);

    var sessions = state.data.sessions || [];
    var sessSel = el('select', { class: 'field', id: 'log-session', 'aria-label': '按会话筛选', style: { marginBottom: '16px' } },
      el('option', { value: '', text: '全部会话' }),
      sessions.map(function (s) { return el('option', { value: s.id, text: '会话：' + (s.display_name || s.name), selected: state.logSession === s.id }); }));
    sessSel.addEventListener('change', function () { state.logSession = sessSel.value; state.logLimit = 100; loadTab('logs', false, true); });
    view.appendChild(sessSel);

    if (!logs) {
      view.appendChild(el('div', { class: 'skeleton skeleton--card' }));
      return;
    }
    if (!logs.length) {
      view.appendChild(emptyBlock('logs', '没有符合条件的记录', '发信 API、管理界面测试发送的记录都会出现在这里（最多保留最近 5000 条）。'));
      return;
    }
    var list = el('div', { class: 'list' });
    logs.forEach(function (rec) { list.appendChild(logRow(rec)); });
    view.appendChild(list);
    if (logs.length >= state.logLimit) {
      view.appendChild(el('div', { style: { textAlign: 'center', marginBottom: '24px' } },
        el('button', { class: 'btn btn--tinted', type: 'button', onclick: function () { state.logLimit = Math.min(1000, state.logLimit + 100); loadTab('logs', false, true); } }, '加载更多')));
    }
  }

  // ----- 接入（API 与密钥） -----
  function apiBase(settings) {
    if (settings && settings.public_url) return String(settings.public_url).replace(/\/+$/, '');
    var port = (settings && settings.api_port) || 18765;
    var host = location.hostname || '127.0.0.1';
    return 'http://' + host + ':' + port;
  }

  function renderApi(view) {
    clear(view);
    var ov = state.data.overview;
    var st = state.data.settings && state.data.settings.settings;
    if (!ov || !st) {
      view.appendChild(el('div', { class: 'skeleton skeleton--card' }));
      return;
    }
    var apiInfo = ov.api || {};
    var base = apiBase(st);
    var statusNode;
    if (apiInfo.running) statusNode = badge('ok', '运行中 · 端口 ' + apiInfo.port, 'checkCircle');
    else if (apiInfo.preview) statusNode = badge('muted', '预览模式未启动', 'minus');
    else if (apiInfo.enabled) statusNode = badge('bad', '启动失败', 'alert');
    else statusNode = badge('muted', '未开启', 'minus');

    var endpoint = el('div', { class: 'card' },
      el('div', { class: 'list-row', style: { padding: '0 0 8px' } },
        el('div', { class: 'row-label' }, el('span', { class: 't-headline', text: '发信接口' }), el('small', { text: 'POST ' + base + '/api/v1/send' })),
        statusNode),
      apiInfo.error ? el('div', { class: 'acct-error', text: apiInfo.error }) : null,
      apiInfo.preview ? el('div', { class: 'field-hint', text: '当前是本地 --web 预览，不启动独立 API 端口；安装到飞牛后按「设置」里的开关与端口监听。' }) : null,
      !apiInfo.running && apiInfo.enabled && !apiInfo.preview ? el('div', { class: 'field-hint', text: '可在「设置」里换一个端口后保存，立即生效。' }) : null,
      !apiInfo.enabled && !apiInfo.preview ? el('div', { class: 'field-hint', text: '独立 API 端口当前关闭；可在「设置」里打开。' }) : null,
      el('div', { class: 'field-hint', text: '鉴权：请求头 X-API-Key: <会话密钥>（在「会话」页复制；或 Authorization: Bearer <会话密钥>）。管理界面本身不走这个端口。' }));
    view.appendChild(endpoint);

    // 用法说明
    view.appendChild(sectionHead('两种发信方式'));
    view.appendChild(el('div', { class: 'card' },
      el('div', { class: 'kv-list', style: { margin: '0 calc(-1 * var(--space-4))' } },
        el('ul', { class: 'kv-list' },
          el('li', null, el('span', { class: 'kv-key', text: '自动均衡' }),
            el('div', { class: 'kv-val' }, '不传 from：在可用账号里按「剩余额度加权」挑选（额度多的多发、少的少发）；所有账号都没填额度时严格交替轮询；失败自动换下一个账号，失败账号进入冷却。')),
          el('li', null, el('span', { class: 'kv-key', text: '指定邮箱' }),
            el('div', { class: 'kv-val' }, '传 "from": "xxx@163.com"（或账号 ID / 账号名称）：只用这个账号发送，不自动切换。'))))));
    view.appendChild(el('div', { class: 't-footnote t-secondary', style: { margin: '-8px 0 16px' }, text: '示例请求（自动均衡）：' }));
    view.appendChild(codeBlock(
      'curl -X POST "' + base + '/api/v1/send" \\\n' +
      '  -H "X-API-Key: mgw_会话密钥" \\\n' +
      '  -H "Content-Type: application/json" \\\n' +
      '  -d \'{"to":"you@qq.com","subject":"服务器告警","text":"磁盘使用率 92%","html":"<p>磁盘使用率 <b>92%</b></p>"}\''
    ));
    view.appendChild(el('div', { class: 't-footnote t-secondary', style: { margin: '-8px 0 16px' }, text: '示例请求（指定从某个邮箱发出）：' }));
    view.appendChild(codeBlock(
      'curl -X POST "' + base + '/api/v1/send" \\\n' +
      '  -H "X-API-Key: mgw_会话密钥" \\\n' +
      '  -H "Content-Type: application/json" \\\n' +
      '  -d \'{"from":"' + (ov.accounts[0] ? ov.accounts[0].email : 'you@163.com') + '","to":["a@qq.com","b@qq.com"],"subject":"每日报告","text":"详见正文"}\''
    ));

    // 字段表
    view.appendChild(sectionHead('请求字段'));
    var fields = el('div', { class: 'list' },
      el('ul', { class: 'kv-list' },
        kv('to', '收件人，字符串或数组（也可逗号分隔）', true),
        kv('subject', '邮件主题', true),
        kv('text', '纯文本正文；与 html 至少填一个', false),
        kv('html', 'HTML 正文；与 text 至少填一个', false),
        kv('from', '指定发件账号：邮箱地址 / 账号 ID / 账号名称（别名 account）；不传则自动均衡', false),
        kv('from_name', '发件人显示名（可选）', false),
        kv('cc / bcc', '抄送 / 密送，字符串或数组（可选）', false),
        kv('attachments', '附件数组 [{filename, content_base64, content_type?}]，总大小 ≤ 10 MB（可选）', false)));
    view.appendChild(fields);
    view.appendChild(el('div', { class: 't-footnote t-secondary', style: { margin: '12px 0 4px' }, text: '响应示例：' }));
    view.appendChild(codeBlock(
      '{\n' +
      '  "ok": true,\n' +
      '  "id": "s_3f8a1c2d9e",\n' +
      '  "mode": "auto",\n' +
      '  "account": {"id": "a_1b2c3d4e", "name": "163 主号", "email": "you@163.com"},\n' +
      '  "message_id": "<...@163.com>",\n' +
      '  "attempts": [{"account_id": "a_1b2c3d4e", "account_email": "you@163.com", "ok": true, "error": "", "ms": 860}],\n' +
      '  "quota": {"daily_limit": 50, "today_ok": 3, "remaining": 47}\n' +
      '}'
    ));
    view.appendChild(el('p', { class: 'form-hint' }, '常见错误码：400 参数错误 / account_not_found；401 unauthorized（密钥缺失或无效）；429 quota_exhausted（今日额度都用完）；502 send_failed（尝试的账号全部失败，响应里带 attempts 明细）；503 no_account / all_cooldown。'));

    // 会话（发信密钥按会话管理）
    var sessions = ov.sessions || [];
    view.appendChild(sectionHead('发信密钥按会话管理'));
    view.appendChild(el('div', { class: 'card' },
      el('p', { class: 't-subhead', style: { margin: '0 0 6px' }, text: '每个会话一个专属的 mgw_ 发信密钥，可在「会话」页新建、复制、轮换或停用；调用 /api/v1/send 时把会话密钥放在请求头 X-API-Key（或 Authorization: Bearer）。' }),
      el('p', { class: 't-footnote t-secondary', style: { margin: '0 0 12px' }, text: sessions.length ? ('当前有 ' + sessions.length + ' 个会话：' + sessions.map(function (s) { return s.display_name || s.name; }).join('、')) : '当前还没有会话，先新建一个再复制密钥给调用方。' }),
      el('button', { class: 'btn btn--tinted btn--small', type: 'button', onclick: function () { switchTab('sessions'); } }, icon('sessions'), '打开会话')));

    // 邮箱式接入：SMTP 收信（原生 BetterGI 等只支持 SMTP 发信的工具）
    var smtpInfo = ov.smtp || {};
    var smtpHost = location.hostname || '127.0.0.1';
    var smtpPort = st.smtp_port || 2525;
    view.appendChild(sectionHead('像邮箱一样接入（SMTP 收信）'));
    view.appendChild(el('div', { class: 'card' },
      el('div', { class: 'list-row', style: { padding: '0 0 8px' } },
        el('div', { class: 'row-label' }, el('span', { class: 't-headline', text: 'SMTP 收信' }), el('small', { text: smtpHost + ':' + smtpPort + ' · AUTH PLAIN / LOGIN · 仅明文' })),
        smtpInfo.running ? badge('ok', '运行中 · 端口 ' + smtpInfo.port, 'checkCircle') : (smtpInfo.preview ? badge('muted', '预览模式未启动', 'minus') : (smtpInfo.enabled ? badge('bad', '启动失败', 'alert') : badge('muted', '未开启', 'minus')))),
      smtpInfo.error ? el('div', { class: 'acct-error', text: smtpInfo.error }) : null,
      smtpInfo.preview ? el('div', { class: 'field-hint', text: '当前是本地 --web 预览，不启动 SMTP 收信端口；安装到飞牛后按「设置」里的开关与端口监听（默认 2525）。' }) : null,
      !smtpInfo.running && smtpInfo.enabled && !smtpInfo.preview ? el('div', { class: 'field-hint', text: '可在「设置」里换一个端口后保存，立即生效。' }) : null,
      !smtpInfo.enabled && !smtpInfo.preview ? el('div', { class: 'field-hint', text: 'SMTP 收信端口当前关闭；可在「设置」里打开。' }) : null,
      el('div', { class: 'field-hint', text: '原生 BetterGI 这类只支持 SMTP 发信的工具不用改代码：把下面几项填进它的邮件通知设置，邮件就会经本网关从 163 / QQ 等账号池发出，自动均衡、冷却与按会话统计和 HTTP API 完全一致。' })));
    view.appendChild(el('div', { class: 'card', style: { marginTop: '12px' } },
      el('div', { class: 'kv-list', style: { margin: '0 calc(-1 * var(--space-4))' } },
        el('ul', { class: 'kv-list' },
          el('li', null, el('span', { class: 'kv-key', text: '服务器' }), el('div', { class: 'kv-val' }, smtpHost)),
          el('li', null, el('span', { class: 'kv-key', text: '端口' }), el('div', { class: 'kv-val' }, String(smtpPort), el('small', { text: '不要填 25 / 465 / 587（BetterGI 会按这三个端口强制不加密 / SSL / STARTTLS）；2525 等其它端口由客户端自动协商为明文' }))),
          el('li', null, el('span', { class: 'kv-key', text: '加密' }), el('div', { class: 'kv-val' }, '不勾选 SSL / STARTTLS（网关只提供明文，请只在局域网或 Tailscale 内使用，不要把端口映射到公网）')),
          el('li', null, el('span', { class: 'kv-key', text: '用户名' }), el('div', { class: 'kv-val' }, '会话标识（如 bettergi，在「会话」页查看）', el('small', { text: '也支持会话 ID，或 bettergi@任意后缀 的邮箱写法' }))),
          el('li', null, el('span', { class: 'kv-key', text: '密码' }), el('div', { class: 'kv-val' }, '该会话的专属 mgw_ 密钥（在「会话」页点「复制密钥」）', el('small', { text: '相当于邮箱的「授权码」；轮换或停用会话后旧密钥立即失效' }))),
          el('li', null, el('span', { class: 'kv-key', text: '发件人' }), el('div', { class: 'kv-val' }, '任意邮箱地址；如果填某个已配置发件账号的邮箱，就固定用该账号发，否则自动均衡', el('small', { text: '真正发出时发件人地址会改写成所选用账号的邮箱，发件人名称保留' })))))));
    view.appendChild(el('div', { class: 't-footnote t-secondary', style: { margin: '16px 0 8px' }, text: '原生 BetterGI 填法（设置 → 通知 → 邮件通知）：' }));
    view.appendChild(codeBlock(
      'SMTP 服务器：' + smtpHost + '\n' +
      'SMTP 端口：' + smtpPort + '\n' +
      'SMTP 用户名：bettergi（换成你的会话标识）\n' +
      'SMTP 密码 / 授权码：mgw_会话密钥（在「会话」页复制）\n' +
      '发件人邮箱：bettergi@local.test（任意；与某个发件账号邮箱一致则固定用该账号）\n' +
      '发件人名称：BetterGI\n' +
      '收件人邮箱：you@qq.com'
    ));
    view.appendChild(el('p', { class: 'form-hint' }, '收到的邮件会出现在「记录」页并带「SMTP 收信」标记，计入所属会话的请求 / 成功 / 失败统计；主题、HTML 正文、附件（如 BetterGI 截图）都会保留。'));

    // 临时高权限 Key（给 Agent 用）
    renderAgentKeys(view, base);
  }

  // ----- 临时高权限 Key（给 Agent 用，mgk_ 开头，带有效期与权限范围） -----
  function remainText(sec) {
    sec = Math.max(0, Math.round(Number(sec || 0)));
    if (sec >= 3600) {
      var h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
      return h + ' 小时' + (m ? ' ' + m + ' 分钟' : '');
    }
    if (sec >= 60) return Math.floor(sec / 60) + ' 分钟';
    return sec + ' 秒';
  }

  function scopeNameList(scopes, catalog) {
    return (scopes || []).map(function (s) {
      var meta = (catalog || []).filter(function (x) { return x.id === s; })[0];
      return meta ? meta.name : s;
    });
  }

  function renderAgentKeys(view, base) {
    var data = state.data.agentKeys;
    if (!data) return;
    var items = data.items || [];
    var catalog = data.scopes || [];
    var activeCount = items.filter(function (k) { return k.status === 'active'; }).length;

    view.appendChild(sectionHead('临时高权限 Key（' + activeCount + ' 个生效中）',
      el('button', { class: 'btn btn--tinted btn--small', type: 'button', onclick: openAgentKeySheet }, icon('plus'), '生成临时 Key')));
    view.appendChild(el('div', { class: 'card' },
      el('p', { class: 't-subhead', style: { margin: '0 0 6px' }, text: '把管理权限临时交给 Agent：生成一个带有效期的 mgk_ Key，可调用 /api/agent/* 读取或修改账号、调用密钥、日志与设置。' }),
      el('p', { class: 't-footnote t-secondary', style: { margin: '0' }, text: '完整 Key 只在生成成功时展示一次，库里只存哈希；到期或被吊销后立即失效，无需手动清理。' })));

    if (!items.length) {
      view.appendChild(emptyBlock('key', '还没有临时 Key', '点击右上角「生成临时 Key」，填写用途与有效期、勾选权限范围即可。'));
      return;
    }
    var list = el('div', { class: 'list' });
    items.forEach(function (k) {
      var st = k.status === 'active' ? badge('ok', '生效中', 'checkCircle')
        : (k.status === 'expired' ? badge('muted', '已过期', 'clock') : badge('bad', '已吊销', 'minus'));
      var scopeChips = el('div', { class: 'scope-chips' }, (k.scopes || []).map(function (s) {
        var meta = catalog.filter(function (x) { return x.id === s; })[0];
        return el('span', { class: 'scope-chip', text: (meta ? meta.name : s) + ' · ' + s });
      }));
      var whenLine = k.status === 'active'
        ? '剩余 ' + remainText(k.remaining_seconds) + ' · 过期时间 ' + fmtTime(k.expires_at)
        : (k.status === 'expired' ? '已于 ' + fmtTime(k.expires_at) + ' 过期' : '已于 ' + fmtTime(k.revoked_at) + ' 吊销');
      var main = el('div', { class: 'row-main' },
        el('div', { class: 'row-title' }, k.name, ' ', el('span', { class: 'inline-code', text: k.prefix })),
        scopeChips,
        el('div', { class: 'row-sub', text: whenLine }),
        el('div', { class: 'row-sub', text: '创建于 ' + fmtTime(k.created_at) + ' · 请求 ' + k.requests + '（成功 ' + k.ok + ' · 失败 ' + k.failed + '）· 最近使用 ' + whenText(k.last_used_at) }));
      var end;
      if (k.status === 'active') {
        var revokeBtn = el('button', { class: 'btn btn--danger btn--small', type: 'button', 'aria-label': '吊销临时 Key ' + k.name }, icon('trash'), '吊销');
        revokeBtn.addEventListener('click', function () {
          armAction(revokeBtn, 'agent-key:' + k.id, '吊销', function () {
            api('agent-keys/' + encodeURIComponent(k.id) + '/revoke', { method: 'POST' }).then(function () {
              toast('已吊销临时 Key「' + k.name + '」', 'ok');
              loadTab('api', true, true);
            }, function (err) { toast(err.message, 'bad'); });
          });
        });
        end = el('div', { class: 'row-end' }, st, revokeBtn);
      } else {
        end = el('div', { class: 'row-end' }, st);
      }
      list.appendChild(el('div', { class: 'result-row' }, main, end));
    });
    view.appendChild(list);
    view.appendChild(el('div', { class: 't-footnote t-secondary', style: { margin: '12px 0 4px' }, text: 'Agent 调用方式：请求头带上 X-API-Key: mgk_…（或 Authorization: Bearer mgk_…）访问 ' + base + '/api/agent/*。' }));
    view.appendChild(codeBlock(
      'curl "' + base + '/api/agent/me" -H "X-API-Key: mgk_你的临时Key"\n' +
      'curl -X POST "' + base + '/api/agent/send" -H "X-API-Key: mgk_你的临时Key" -H "Content-Type: application/json" \\\n' +
      '  -d \'{"to":"you@qq.com","subject":"告警","text":"磁盘使用率 92%"}\''
    ));
  }

  function openAgentKeySheet() {
    var data = state.data.agentKeys || {};
    var catalog = data.scopes || [];
    var defTtl = data.default_ttl_minutes || 60;
    var minTtl = data.min_ttl_minutes || 1;
    var maxTtl = data.max_ttl_minutes || 1440;
    var nameIn = inputEl('ak-name', { placeholder: '如：webhook-hub 迁移 / Agent 临时维护' });
    var ttlIn = inputEl('ak-ttl', { value: String(defTtl), inputmode: 'numeric' });
    var boxes = catalog.map(function (s) {
      var cb = el('input', { type: 'checkbox', id: 'ak-scope-' + s.id, value: s.id, checked: true });
      var row = el('label', { class: 'check-row', for: 'ak-scope-' + s.id },
        cb,
        el('span', { class: 'check-text' },
          el('span', { class: 'check-name' }, s.name, el('code', { text: s.id })),
          el('span', { class: 'check-desc', text: s.description })));
      return { cb: cb, row: row };
    });
    var errBox = el('div', { class: 'field-error', role: 'alert' });
    var createBtn = el('button', { class: 'btn btn--prominent', type: 'button' }, '生成临时 Key');
    var body = [
      fieldGroup('用途 / 领取人', nameIn, '给谁、用来做什么，方便以后辨认（最长 80 字）'),
      fieldGroup('有效期（分钟）', ttlIn, minTtl + ' ~ ' + maxTtl + ' 分钟，默认 ' + defTtl + ' 分钟（最长 24 小时）；到期自动失效'),
      el('div', { class: 'field-group' },
        el('span', { class: 'field-label', text: '权限范围' }),
        el('div', { class: 'check-list', role: 'group', 'aria-label': '权限范围' }, boxes.map(function (b) { return b.row; })),
        el('div', { class: 'field-hint', text: '按需勾选：只读查看、发信、管理账号或调用密钥、修改设置。默认全选。' })),
      errBox
    ];
    createBtn.addEventListener('click', function () {
      errBox.textContent = '';
      var ttl = Number(ttlIn.value);
      if (!isFinite(ttl) || ttl < minTtl || ttl > maxTtl || Math.floor(ttl) !== ttl) {
        errBox.textContent = '有效期应为 ' + minTtl + ' ~ ' + maxTtl + ' 之间的整数分钟';
        return;
      }
      var picked = boxes.filter(function (b) { return b.cb.checked; }).map(function (b) { return b.cb.value; });
      if (!picked.length) { errBox.textContent = '请至少勾选一项权限范围'; return; }
      createBtn.disabled = true;
      api('agent-keys', { method: 'POST', body: { name: nameIn.value.trim(), ttl_minutes: ttl, scopes: picked } }).then(function (res) {
        loadTab('api', true, true);
        var item = res.item;
        var base = apiBase(state.data.settings && state.data.settings.settings);
        var reveal = el('div', { class: 'key-reveal' },
          el('div', { class: 'key-cap', text: '请立即复制保存，关闭后将无法再次查看这个临时 Key（过期或遗失只能重新生成）' }),
          el('code', { text: item.key }),
          el('button', { class: 'btn btn--tinted btn--small', type: 'button', onclick: function () { copyText(item.key, this); } }, icon('copy'), '复制临时 Key'));
        openSheet('临时 Key 已生成', [
          el('div', { class: 'field-hint', style: { marginTop: '0' }, text: '「' + item.name + '」· 权限 ' + item.scopes.length + ' 项：' + scopeNameList(item.scopes, catalog).join('、') + ' · ' + fmtTime(item.expires_at) + ' 过期（' + remainText(item.remaining_seconds) + ' 后）' }),
          reveal,
          el('div', { class: 'field-hint', style: { margin: '12px 0 4px' }, text: 'Agent 调用示例（请求头二选一：X-API-Key 或 Authorization: Bearer）：' }),
          codeBlock(
            'curl "' + base + '/api/agent/me" -H "X-API-Key: ' + item.key + '"\n' +
            'curl "' + base + '/api/agent/accounts" -H "Authorization: Bearer ' + item.key + '"'
          ),
          el('div', { class: 'field-hint', text: '可用接口：/api/agent/me 查看自身；/api/agent/send 发信；/api/agent/accounts、keys、logs、stats、settings 按勾选的权限开放。' })
        ], [el('button', { class: 'btn btn--prominent', type: 'button', onclick: closeSheet }, '我已保存')]);
      }, function (err) {
        createBtn.disabled = false;
        errBox.textContent = err.message || '生成失败';
      });
    });
    openSheet('生成临时 Key', body, [el('button', { class: 'btn btn--plain', type: 'button', onclick: closeSheet }, '取消'), createBtn]);
  }

  function kv(key, val, required) {
    return el('li', null,
      el('span', { class: 'kv-key', text: key }),
      el('div', { class: 'kv-val' }, val, required ? el('small', { text: '必填' }) : null));
  }

  // ----- 设置 -----
  function renderSettings(view) {
    clear(view);
    var d = state.data.settings;
    if (!d) {
      view.appendChild(el('div', { class: 'skeleton skeleton--card' }));
      return;
    }
    var st = d.settings;
    var apiInfo = (state.data.overview && state.data.overview.api) || d.api || {};
    var smtpInfo = d.smtp || (state.data.overview && state.data.overview.smtp) || {};

    var enabledSw = el('button', { class: 'switch', type: 'button', role: 'switch', 'aria-checked': st.api_enabled ? 'true' : 'false', 'aria-label': '开放独立发信 API 端口' });
    enabledSw.addEventListener('click', function () { enabledSw.setAttribute('aria-checked', enabledSw.getAttribute('aria-checked') === 'true' ? 'false' : 'true'); });
    var bindIn = inputEl('s-bind', { value: st.api_bind, placeholder: '0.0.0.0' });
    var portIn = inputEl('s-port', { value: String(st.api_port), inputmode: 'numeric' });
    var smtpSw = el('button', { class: 'switch', type: 'button', role: 'switch', 'aria-checked': st.smtp_enabled ? 'true' : 'false', 'aria-label': '开放 SMTP 收信端口（邮箱式接入）' });
    smtpSw.addEventListener('click', function () { smtpSw.setAttribute('aria-checked', smtpSw.getAttribute('aria-checked') === 'true' ? 'false' : 'true'); });
    var smtpBindIn = inputEl('s-smtp-bind', { value: st.smtp_bind, placeholder: '0.0.0.0' });
    var smtpPortIn = inputEl('s-smtp-port', { value: String(st.smtp_port), inputmode: 'numeric' });
    var coolIn = inputEl('s-cool', { value: String(st.cooldown_minutes), inputmode: 'numeric' });
    var attemptsIn = inputEl('s-attempts', { value: String(st.max_attempts), inputmode: 'numeric' });
    var urlIn = inputEl('s-url', { value: st.public_url || '', placeholder: '可选，如 http://100.100.10.77:18765' });

    view.appendChild(sectionHead('发信 API 端口'));
    view.appendChild(el('div', { class: 'card' },
      el('div', { class: 'form-static', style: { padding: '4px 0 12px' } },
        el('div', { class: 'static-label' }, el('span', { text: '开放独立发信 API 端口' }), el('small', { text: '关闭后只能经飞牛统一网关调用 /api/v1/send；管理界面不受影响' })),
        enabledSw),
      el('div', { class: 'field-row-2' },
        fieldGroup('监听地址', bindIn, '0.0.0.0 = 局域网/Tailscale 可访问'),
        fieldGroup('端口', portIn, '1024 ~ 65535')),
      fieldGroup('对外访问地址（可选）', urlIn, '只用于在「接入」页拼接 curl 示例；不填则自动用当前访问域名 + 端口'),
      el('div', { class: 'field-hint' }, '当前状态：' + (apiInfo.running ? '运行中 ' + apiInfo.bind + ':' + apiInfo.port : (apiInfo.preview ? '本地预览模式未启动（安装到飞牛后生效）' : (apiInfo.enabled ? '启动失败 ' + (apiInfo.error || '') : '已关闭'))) + '。保存后立即生效，无需重启应用。')));

    view.appendChild(sectionHead('SMTP 收信端口（像邮箱一样接入）'));
    view.appendChild(el('div', { class: 'card' },
      el('div', { class: 'form-static', style: { padding: '4px 0 12px' } },
        el('div', { class: 'static-label' }, el('span', { text: '开放 SMTP 收信端口' }), el('small', { text: '给原生 BetterGI 等只支持 SMTP 发信的工具当邮箱用：用户名填会话标识，密码填会话专属 mgw_ 密钥' })),
        smtpSw),
      el('div', { class: 'field-row-2' },
        fieldGroup('监听地址', smtpBindIn, '0.0.0.0 = 局域网/Tailscale 可访问'),
        fieldGroup('端口', smtpPortIn, '推荐 2525；不要用 25 / 465 / 587')),
      el('div', { class: 'field-hint' }, '当前状态：' + (smtpInfo.running ? '运行中 ' + smtpInfo.bind + ':' + smtpInfo.port : (smtpInfo.preview ? '本地预览模式未启动（安装到飞牛后生效）' : (smtpInfo.enabled ? '启动失败 ' + (smtpInfo.error || '') : '已关闭'))) + '。仅明文（不提供 SSL / STARTTLS），请只在局域网或 Tailscale 内开放，不要映射到公网；保存后立即生效，无需重启应用。')));

    view.appendChild(sectionHead('自动均衡与重试'));
    view.appendChild(el('div', { class: 'card' },
      el('div', { class: 'field-row-2' },
        fieldGroup('失败冷却（分钟）', coolIn, '账号发送失败后，自动模式在此时长内不再选它；0 = 不冷却'),
        fieldGroup('单次最多尝试账号数', attemptsIn, '自动模式下发送失败会自动换下一个账号')),
      el('p', { class: 'form-hint' }, '均衡规则：已经填了「每日额度」的账号，按今日剩余额度加权（额度多的多发）；没填额度的账号按已知额度账号的平均剩余参与；全部没填额度时严格按账号交替轮换。')));

    var errBox = el('div', { class: 'field-error', role: 'alert' });
    var saveBtn = el('button', { class: 'btn btn--prominent', type: 'button' }, '保存设置');
    saveBtn.addEventListener('click', function () {
      errBox.textContent = '';
      var payload = {
        api_enabled: enabledSw.getAttribute('aria-checked') === 'true',
        api_bind: bindIn.value.trim(),
        api_port: Number(portIn.value),
        smtp_enabled: smtpSw.getAttribute('aria-checked') === 'true',
        smtp_bind: smtpBindIn.value.trim(),
        smtp_port: Number(smtpPortIn.value),
        cooldown_minutes: Number(coolIn.value),
        max_attempts: Number(attemptsIn.value),
        public_url: urlIn.value.trim()
      };
      if (!payload.api_bind) { errBox.textContent = '请填写监听地址'; return; }
      if (!payload.api_port || payload.api_port < 1024 || payload.api_port > 65535) { errBox.textContent = '端口应在 1024 ~ 65535 之间'; return; }
      if (!payload.smtp_bind) { errBox.textContent = '请填写 SMTP 监听地址'; return; }
      if (!payload.smtp_port || payload.smtp_port < 1024 || payload.smtp_port > 65535) { errBox.textContent = 'SMTP 端口应在 1024 ~ 65535 之间'; return; }
      if (payload.api_enabled && payload.smtp_enabled && payload.api_port === payload.smtp_port) { errBox.textContent = 'SMTP 收信端口不能与发信 API 端口相同，请换一个端口（如 2525）'; return; }
      if (payload.cooldown_minutes < 0 || !isFinite(payload.cooldown_minutes)) { errBox.textContent = '失败冷却应为不小于 0 的整数'; return; }
      if (payload.max_attempts < 1 || payload.max_attempts > 20) { errBox.textContent = '最多尝试账号数应在 1 ~ 20 之间'; return; }
      saveBtn.disabled = true;
      api('settings', { method: 'POST', body: payload }).then(function (res) {
        saveBtn.disabled = false;
        state.data.settings = res;
        state.data.overview = null;
        toast('设置已保存', 'ok');
        Promise.all([api('overview').then(function (d2) { state.data.overview = d2; })]).then(function () { renderView(); updateSidebarFoot(); });
      }, function (err) {
        saveBtn.disabled = false;
        errBox.textContent = err.message || '保存失败';
      });
    });
    view.appendChild(saveBtn);
    view.appendChild(errBox);

    // 快速发信测试
    view.appendChild(sectionHead('快速发信测试'));
    var toIn = inputEl('q-to', { placeholder: '收件邮箱，如 you@qq.com', type: 'email' });
    var subjIn = inputEl('q-subject', { value: '邮件网关测试邮件' });
    var textIn = el('textarea', { class: 'field', id: 'q-text', placeholder: '正文（留空则发送默认测试内容）' });
    var modeSel = el('select', { class: 'field', id: 'q-mode', 'aria-label': '发件方式' },
      el('option', { value: '', text: '自动均衡（推荐先这样测）' }),
      ((state.data.overview && state.data.overview.accounts) || []).map(function (a) {
        return el('option', { value: a.id, text: '指定账号：' + a.name + ' · ' + a.email });
      }));
    var qResult = el('div', { class: 'field-hint', role: 'status' });
    var qBtn = el('button', { class: 'btn btn--tinted', type: 'button' }, icon('send'), '发送测试邮件');
    qBtn.addEventListener('click', function () {
      var to = toIn.value.trim();
      if (!to) { qResult.className = 'field-error'; qResult.textContent = '请填写收件邮箱'; return; }
      qResult.className = 'field-hint';
      qResult.textContent = '正在发送…';
      qBtn.disabled = true;
      var payload = { to: to, subject: subjIn.value.trim() || '邮件网关测试邮件', text: textIn.value || '这是一封来自飞牛「邮件网关」的测试邮件。' };
      if (modeSel.value) payload.account = modeSel.value;
      api('actions/send', { method: 'POST', body: payload }).then(function (res) {
        qBtn.disabled = false;
        qResult.className = 'field-hint t-ok';
        qResult.textContent = '发送成功：账号「' + res.account.name + '」(' + res.account.email + ') 发出，共尝试 ' + res.attempts.length + ' 个账号，耗时 ' + res.attempts[res.attempts.length - 1].ms + ' ms';
        toast('测试邮件已发送', 'ok');
        state.data.overview = null;
        api('overview').then(function (d2) { state.data.overview = d2; });
      }, function (err) {
        qBtn.disabled = false;
        qResult.className = 'field-error';
        qResult.textContent = err.message || '发送失败';
      });
    });
    view.appendChild(el('div', { class: 'card' },
      fieldGroup('收件邮箱', toIn, ''),
      fieldGroup('主题', subjIn, ''),
      fieldGroup('正文', textIn, ''),
      fieldGroup('发件方式', modeSel, '不指定时按剩余额度加权自动均衡'),
      qBtn, qResult));
  }

  // ----- 启动 -----
  function tick() {
    if (document.hidden) return;
    loadTab(state.tab, true, true);
  }

  function initApp() {
    state.embedded = isEmbedded();
    renderShell();
    if (!location.hash) {
      try { history.replaceState(null, '', '#/overview'); } catch (e) { /* ignore */ }
    }
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && state.sheetClose) state.sheetClose();
    });
    window.addEventListener('hashchange', function () {
      var t = tabFromHash();
      if (t !== state.tab) switchTab(t);
    });
    switchTab(tabFromHash());
    setInterval(tick, REFRESH_MS);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initApp);
  } else {
    initApp();
  }
})();