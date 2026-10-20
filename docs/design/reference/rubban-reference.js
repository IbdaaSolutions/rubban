/* Rubban board — reference renderer for the design system. Builds the components and the three
   layout directions as HTML strings from one invented project ("harbour"), in English or Arabic.
   window.Rubban.c.* are components; window.Rubban.dir.<a|b|c>.* are whole screens. */
(function () {
  'use strict';

  // ---------------------------------------------------------------- strings (en / ar)
  var S = {
    en: {
      st: { working: 'Working', waiting: 'Waiting on me', ready: 'Ready to review', idle: 'Idle', stopped: 'Stopped', offline: 'Offline', stale: 'Stale' },
      needsYou: 'Needs you', lead: 'Lead', agents: 'Agents', team: 'Team', search: 'Search', queue: 'Needs you',
      needs2: '2 need you', elsewhere: '1 needs you', searchConv: 'Search conversations',
      all: 'All', allConv: 'All conversations', settings: 'Project settings',
      allowOnce: 'Allow once', deny: 'Deny', answerTerm: 'Answer in terminal',
      session: 'Session', terminal: 'Terminal', claudeApp: 'Claude app', openClaude: 'Open in Claude app',
      interrupt: 'Interrupt', history: 'History', newConv: 'New conversation', more: 'More actions', back: 'Back',
      replyLead: 'Reply to the lead', replyYou: 'Reply to you', fromLead: 'From the lead', you: 'You', to: 'To',
      mention: '@ Mention', send: 'Send', hint: 'Ctrl or ⌘ + Enter to send',
      phRoom: 'Message the lead — mention agents to bring them in', phAgent: 'Message ',
      busy: 'The session is busy; write when it has finished.',
      offWaiting: function (n) { return 'Answer ' + n + '’s question first. The message box stays off while it waits.'; },
      intWaiting: function (n) { return 'Interrupt is off while ' + n + ' waits: Esc would answer its question.'; },
      recRoom: 'A record of replies: your messages and the lead’s final reply to each.',
      recAgent: 'A record of replies: your messages and this agent’s final reply to each.',
      recLink: 'Full session in the terminal',
      workingOn: function (n) { return n + ' is working on a request from the lead…'; },
      running: function (t) { return 'Running ' + t; }, tools: function (k) { return k + ' tools'; }, mins: function (k) { return k + ' min'; },
      asks: function (n, t) { return n + ' asks to use ' + t; }, inDir: 'in',
      permWhy: 'Only you answer this. The message box and Interrupt stay off until you do.',
      liveSession: 'Live session', thisTurn: 'This turn', started: 'Started', onReq: 'On a request from the lead',
      openThread: 'Open thread', newReply: 'New reply', permission: 'Permission', runningNow: 'Running now', quiet: 'Quiet',
      oneOf: '1 of 3', keys: ['J / K move', 'Enter open', 'T terminal', 'No key answers a permission'],
      openComputer: 'Open on this computer', close: 'Close', path: 'Path', size: 'Size', length: 'Length', madeBy: 'Made by', inReply: 'In',
      fileNote: 'Streamed from the host over your home network. Nothing leaves it.',
      replyAt: 'the lead’s reply, 09:31', teamCount: 'Team · 6', projects: 'Projects',
      lighthouseItem: 'ios asks to use Bash', lighthouseProj: 'lighthouse',
      replyItem: 'studio finished a 38-second cut',
      leadItem: 'The lead replied to you'
    },
    ar: {
      st: { working: 'قيد العمل', waiting: 'بانتظاري', ready: 'جاهزة للمراجعة', idle: 'خاملة', stopped: 'متوقفة', offline: 'بلا إشارة', stale: 'إشارة قديمة' },
      needsYou: 'بانتظارك', lead: 'القائدة', agents: 'الوكلاء', team: 'الفريق', search: 'البحث', queue: 'بانتظارك',
      needs2: 'جلستان بانتظارك', elsewhere: 'جلسة واحدة بانتظارك', searchConv: 'ابحث في المحادثات',
      all: 'الكل', allConv: 'كل المحادثات', settings: 'إعدادات المشروع',
      allowOnce: 'اسمح مرة واحدة', deny: 'ارفض', answerTerm: 'أجب في الطرفية',
      session: 'الجلسة', terminal: 'الطرفية', claudeApp: 'تطبيق Claude', openClaude: 'افتح في تطبيق Claude',
      interrupt: 'أوقف الجولة', history: 'سجلّ المحادثات', newConv: 'محادثة جديدة', more: 'إجراءات أخرى', back: 'رجوع',
      replyLead: 'ردّ على القائدة', replyYou: 'ردّ عليك', fromLead: 'من القائدة', you: 'أنت', to: 'إلى',
      mention: '@ اذكر', send: 'أرسل', hint: 'اضغط Ctrl أو ⌘ مع Enter للإرسال',
      phRoom: 'اكتب إلى القائدة، واذكر الوكلاء لإشراكهم', phAgent: 'اكتب إلى ',
      busy: 'الجلسة مشغولة؛ اكتب حين تنتهي.',
      offWaiting: function (n) { return 'أجب أولًا عن سؤال ' + n + '. تبقى خانة الرسالة معطّلة ما دام ينتظر.'; },
      intWaiting: function (n) { return 'لا يمكن إيقاف الجولة ما دام ' + n + ' ينتظر جوابك: فالضغط على Esc يجيب عن سؤاله.'; },
      recRoom: 'سجلّ الردود: رسائلك وآخر ردّ للقائدة على كلٍّ منها.',
      recAgent: 'سجلّ الردود: رسائلك وآخر ردّ لهذا الوكيل على كلٍّ منها.',
      recLink: 'الجلسة كاملة في الطرفية',
      workingOn: function (n) { return 'العمل جارٍ لدى ' + n + ' على طلب من القائدة…'; },
      running: function (t) { return 'يشغّل ' + t; }, tools: function (k) { return k + ' أدوات'; }, mins: function (k) { return k + ' دقائق'; },
      asks: function (n, t) { return 'يطلب ' + n + ' إذنًا لاستخدام ' + t; }, inDir: 'في',
      permWhy: 'أنت وحدك تجيب عن هذا. تبقى خانة الرسالة وزر إيقاف الجولة معطّلَين حتى تجيب.',
      liveSession: 'الجلسة المباشرة', thisTurn: 'هذه الجولة', started: 'بدأت', onReq: 'على طلب من القائدة',
      openThread: 'افتح المحادثة', newReply: 'ردّ جديد', permission: 'إذن', runningNow: 'تعمل الآن', quiet: 'هادئة',
      oneOf: '1 من 3', keys: ['J / K للتنقل', 'Enter للفتح', 'T للطرفية', 'لا مفتاح يجيب عن إذن'],
      openComputer: 'افتح على هذا الحاسوب', close: 'أغلق', path: 'المسار', size: 'الحجم', length: 'المدة', madeBy: 'أعدّه', inReply: 'في',
      fileNote: 'يُعرض من الجهاز المضيف عبر شبكتك المنزلية، ولا يغادرها.',
      replyAt: 'ردّ القائدة، 09:31', teamCount: 'الفريق · 6', projects: 'المشاريع',
      lighthouseItem: 'يطلب ios إذنًا لاستخدام Bash', lighthouseProj: 'lighthouse',
      replyItem: 'أنهى studio نسخة مدتها 38 ثانية',
      leadItem: 'ردّت عليك القائدة'
    }
  };

  // ---------------------------------------------------------------- the invented project
  var AG = {
    lead: { model: 'opus', state: 'ready', en: ['Lead', 'Coordinates the team', '1 min ago', 'Claude Code (Stop)', 'Reply to you: {studio} finished a 38 s cut'], ar: ['القائدة', 'تنسّق عمل الفريق', 'قبل دقيقة', 'Claude Code (Stop)', 'ردّ عليك: أنهى {studio} نسخة من 38 ثانية'] },
    api: { model: 'sonnet', state: 'working', live: { tool: 'Bash', n: 7, m: 3 }, en: ['api', 'Backend API', '4 s ago', 'Claude Code (PreToolUse)', 'Checking the `2.4.0` version string'], ar: ['api', 'واجهة API الخلفية', 'قبل 4 ثوانٍ', 'Claude Code (PreToolUse)', 'يتحقق من رقم الإصدار `2.4.0`'] },
    web: { model: 'sonnet', state: 'waiting', en: ['web', 'Website', '2 min ago', 'Claude Code (PermissionRequest)', 'Wants permission to use Bash'], ar: ['web', 'الموقع', 'قبل دقيقتين', 'Claude Code (PermissionRequest)', 'يطلب إذنًا لاستخدام {Bash}'] },
    studio: { model: 'opus', state: 'ready', en: ['studio', 'Video and design', '4 min ago', 'Claude Code (Stop)', 'Reply to the lead: a 38 s promo cut'], ar: ['studio', 'الفيديو والتصميم', 'قبل 4 دقائق', 'Claude Code (Stop)', 'ردّ على القائدة: فيديو ترويجي من 38 ثانية'] },
    app: { model: 'sonnet', state: 'idle', en: ['app', 'Mobile app', '2 h ago', 'Claude Code (Stop)', 'Release notes for 2.4 are in'], ar: ['app', 'تطبيق الجوال', 'قبل ساعتين', 'Claude Code (Stop)', 'ملاحظات إصدار 2.4 جاهزة'] },
    infra: { model: 'sonnet', state: 'stale', en: ['infra', 'Deploy scripts', '41 min ago', 'process check', 'No signal for 41 min — state not known'], ar: ['infra', 'سكربتات النشر', 'قبل 41 دقيقة', 'فحص العملية', 'لا إشارة منذ 41 دقيقة، والحالة غير معروفة'] },
    docs: { model: 'haiku', state: 'stopped', en: ['docs', 'Docs site', 'yesterday', 'rub command', 'Stopped with rub down'], ar: ['docs', 'موقع التوثيق', 'أمس', 'أمر rub', 'أُوقف بالأمر `rub down`'] }
  };
  var ORDER = ['api', 'web', 'studio', 'app', 'infra', 'docs'];
  function ag(id, L) { var a = AG[id], t = a[L]; return { id: id, model: a.model, state: a.state, live: a.live, name: t[0], role: t[1], ago: t[2], src: t[3], sum: t[4] }; }

  var MSG = {
    en: {
      you1: 'Make a promo video of the 2.4 release, under 45 seconds. @studio @web',
      lead1: 'Plan:\n- **{web}** pulls the release notes and takes fresh screenshots.\n- **{studio}** cuts the video from them.\n- **{api}** confirms the version string.\nI’ve sent each of them their part.',
      lead2: '{studio} finished a 38-second cut. {web} is waiting for your permission to refresh the screenshots, so the cut still uses 2.3 images.',
      apiReq: 'Confirm the release is 2.4.0 everywhere: the version endpoint, `pyproject.toml` and the changelog. Report any mismatch.',
      webReq: 'Refresh the release screenshots for 2.4 so {studio} can use them.',
      studioReq: 'Cut a promo video for 2.4, under 45 seconds, from {web}’s screenshots.',
      studio1: 'Done: a 38-second cut in two sizes.\n**Next:** the screenshots are from 2.3; I’ll swap them in when {web} has new ones.'
    },
    ar: {
      you1: 'اصنعي فيديو ترويجيًا لإصدار 2.4 لا يتجاوز 45 ثانية. @studio @web',
      lead1: 'الخطة:\n- يجمع **{web}** ملاحظات الإصدار ويلتقط لقطات شاشة جديدة.\n- يُعدّ **{studio}** الفيديو منها.\n- يتحقق **{api}** من رقم الإصدار.\nأرسلتُ إلى كلٍّ منهم مهمته.',
      lead2: 'أنهى {studio} نسخة مدتها 38 ثانية. وينتظر {web} إذنك لتحديث لقطات الشاشة، لذا ما زالت النسخة تستخدم صور الإصدار 2.3.',
      apiReq: 'تأكّد أن رقم الإصدار 2.4.0 في كل مكان: نقطة الإصدار، و`pyproject.toml`، وسجلّ التغييرات. وأبلغني بأي اختلاف.',
      webReq: 'حدّث لقطات شاشة إصدار 2.4 ليستخدمها {studio}.',
      studioReq: 'أعدّ فيديو ترويجيًا لإصدار 2.4 لا يتجاوز 45 ثانية، من لقطات {web}.',
      studio1: 'تمّ: نسخة مدتها 38 ثانية بمقاسين.\n**التالي:** اللقطات من الإصدار 2.3، وسأستبدلها حين تصل لقطات {web} الجديدة.'
    }
  };
  var PERM = { tool: 'Bash', cmd: 'npx playwright test e2e/screenshots.spec.ts --update-snapshots', cwd: '~/code/harbour/web' };
  var FILES = [
    { name: 'promo-v2.4.mp4', meta: '1920×1080 · 0:38 · 24 MB', path: '~/code/harbour/studio/out/promo-v2.4.mp4', size: '24 MB', len: '0:38' },
    { name: 'promo-v2.4-vertical.mp4', meta: '1080×1920 · 0:38 · 21 MB', path: '~/code/harbour/studio/out/promo-v2.4-vertical.mp4', size: '21 MB', len: '0:38' }
  ];

  // ---------------------------------------------------------------- primitives
  function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }
  function ltr(s, cls) { return '<bdi dir="ltr"' + (cls ? ' class="' + cls + '"' : '') + '>' + esc(s) + '</bdi>'; }
  // tiny markdown: **bold**, `code`, @mention, {ltr name}, "- " lists, paragraphs
  function inline(s) {
    return esc(s)
      .replace(/`([^`]+)`/g, '<code dir="ltr">$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/@([a-z]+)/g, '<bdi dir="ltr" class="rb-mention">@$1</bdi>')
      .replace(/\{([^}]+)\}/g, '<bdi dir="ltr">$1</bdi>');
  }
  function md(s) {
    var out = [], list = null;
    s.split('\n').forEach(function (line) {
      if (line.indexOf('- ') === 0) { list = list || []; list.push('<li>' + inline(line.slice(2)) + '</li>'); return; }
      if (list) { out.push('<ul>' + list.join('') + '</ul>'); list = null; }
      out.push('<p>' + inline(line) + '</p>');
    });
    if (list) out.push('<ul>' + list.join('') + '</ul>');
    return out.join('');
  }

  var IC = {
    terminal: '<path d="M4 5h16v14H4z"/><path d="M7.5 9.5l3 2.5-3 2.5M12.5 15h4"/>',
    claude: '<path d="M14 4h6v6M20 4l-8.5 8.5M18 14v6H4V6h6"/>',
    history: '<path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1"/><path d="M3.5 4v4h4M12 7.5V12l3 2"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    interrupt: '<rect x="6.5" y="6.5" width="11" height="11" rx="1.5"/>',
    more: '<path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="3.2"/>',
    video: '<path d="M3 6.5h12v11H3z"/><path d="M15 10.5l6-3.5v10l-6-3.5"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
    send: '<path d="M4 12l16-8-5.5 16-3-6.5z"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.3-4.3"/>',
    play: '<path d="M8 5.5v13l10.5-6.5z" fill="currentColor" stroke="none"/>',
    folder: '<path d="M3 6.5h6l2 2h10v10H3z"/>',
    back: '<path d="M15 5l-7 7 7 7"/>',
    fwd: '<path d="M9 5l7 7-7 7"/>',
    down: '<path d="M6 9l6 6 6-6"/>',
    team: '<circle cx="9" cy="8.5" r="3"/><path d="M3 20c.5-3.5 3-5.5 6-5.5s5.5 2 6 5.5M16 5.6a3 3 0 0 1 0 5.8M21 20c-.3-2.6-1.6-4.4-3.5-5.2"/>',
    room: '<path d="M4 5h16v11H9.5L4 20z"/>',
    sliders: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
    flag: '<path d="M6 22V3M6 4h12l-3.5 4 3.5 4H6"/>',
    at: '<circle cx="12" cy="12" r="3.5"/><path d="M15.5 12v1.5a2.5 2.5 0 0 0 5 0V12a8.5 8.5 0 1 0-3.4 6.8"/>'
  };
  function icon(n, cls, flip) { return '<svg class="rb-i' + (cls ? ' ' + cls : '') + (flip ? ' rb-flip' : '') + '" viewBox="0 0 24 24" aria-hidden="true">' + IC[n] + '</svg>'; }

  // State glyphs: the board's buoyage shapes (LaneIcon.tsx) plus Stopped and Stale (proposed).
  var GLYPH = {
    working: '<path d="M12 2 L15 12 L12 22 L9 12 Z" fill="currentColor"/>',
    waiting: '<path d="M6 22 V3 M6 4 H18 L14.5 8 L18 12 H6"/>',
    ready: '<path d="M12 3 L20 19 H4 Z" fill="currentColor"/>',
    idle: '<path d="M3 10 Q7.5 7 12 10 T21 10 M3 15 Q7.5 12 12 15 T21 15"/>',
    offline: '<path d="M5 5 H19 V19 H5 Z M8 8 L16 16 M16 8 L8 16"/>',
    stopped: '<circle cx="12" cy="12" r="9"/><path d="M7.5 12 H16.5"/>',
    stale: '<circle cx="12" cy="12" r="10" stroke-dasharray="3 3"/><path d="M12 7v5.5l3 2"/>'
  };
  function glyph(st, cls) { return '<svg class="rb-i rb-i--sm is-' + st + (cls ? ' ' + cls : '') + '" viewBox="0 0 24 24" aria-hidden="true">' + GLYPH[st] + '</svg>'; }

  var MARK = '<svg class="rb-mark" viewBox="0 0 64 64" aria-hidden="true"><rect width="64" height="64" rx="14" fill="#0e1a24"/><path d="M32 8 L40 32 L32 56 L24 32 Z" fill="#5cc3be"/><circle cx="32" cy="32" r="22" fill="none" stroke="#e6eef2" stroke-width="3"/></svg>';

  // ---------------------------------------------------------------- components
  var c = {};
  c.state = function (L, st, o) { o = o || {}; return '<span class="rb-state is-' + st + (o.chip ? ' rb-state--chip' : '') + '">' + glyph(st) + '<span>' + esc(S[L].st[st]) + '</span></span>'; };
  c.src = function (L, a) { return '<span class="rb-src">' + ltr(a.src) + ' · ' + esc(a.ago) + '</span>'; };
  c.btn = function (label, o) {
    o = o || {};
    var cls = 'rb-btn' + (o.primary ? ' rb-btn--primary' : '') + (o.quiet ? ' rb-btn--quiet' : '') + (o.iconOnly ? ' rb-btn--icon' : '') + (o.touch ? ' rb-btn--touch' : '') + (o.block ? ' rb-btn--block' : '');
    var ic = o.icon ? icon(o.icon, '', o.flip) : '';
    var dis = o.disabled ? ' aria-disabled="true"' + (o.why ? ' title="' + esc(o.why) + '"' : '') : '';
    return '<button class="' + cls + '"' + dis + (o.iconOnly ? ' aria-label="' + esc(label) + '"' : '') + '>' + ic + (o.iconOnly ? '' : '<span>' + esc(label) + '</span>') + '</button>';
  };
  // The real session, one action away: the same control everywhere.
  c.session = function (L, o) {
    o = o || {}; var s = S[L];
    var cls = 'rb-session' + (o.touch ? ' rb-session--touch' : '') + (o.block ? ' rb-session--block' : '');
    if (o.iconOnly) return '<span class="' + cls + '" role="group" aria-label="' + esc(s.session) + '"><button aria-label="' + esc(s.terminal) + '">' + icon('terminal') + '</button><button aria-label="' + esc(s.openClaude) + '">' + icon('claude', '', true) + '</button></span>';
    return '<span class="' + cls + '" role="group" aria-label="' + esc(s.session) + '">' + (o.key ? '<span class="rb-session-k">' + esc(s.session) + '</span>' : '') + '<button>' + icon('terminal') + '<span>' + esc(s.terminal) + '</span></button><button>' + icon('claude', '', true) + '<span>' + esc(o.short ? s.claudeApp : s.openClaude) + '</span></button></span>';
  };
  c.live = function (L, a, o) {
    o = o || {}; var s = S[L], v = a.live; if (!v) return '';
    var ticks = ''; for (var i = 0; i < v.n; i++) ticks += '<i></i>';
    return '<span class="rb-live">' + (o.glyph ? glyph('working') : '') + '<span>' + s.running(ltr(v.tool)) + '</span><span class="rb-sep">·</span><span class="rb-ticks" aria-hidden="true">' + ticks + '</span><span>' + esc(s.tools(v.n)) + '</span><span class="rb-sep">·</span><span>' + esc(s.mins(v.m)) + '</span></span>';
  };
  c.toolog = function () { return '<div class="rb-toolog"><span><b>Read</b></span><span><b>Grep</b></span><span><b>Bash</b></span></div>'; };
  c.row = function (L, a, o) {
    o = o || {};
    return '<div class="rb-row' + (o.current ? ' is-current' : '') + (o.lead ? ' rb-row--lead' : '') + '"' + (o.current ? ' aria-current="page"' : '') + '>' + glyph(a.state) +
      '<span class="rb-row-name">' + (a.id === 'lead' ? '<b>' + esc(a.name) + '</b>' : '<b>' + ltr(a.name) + '</b>') + '<span class="rb-row-role">' + esc(a.role) + '</span></span>' +
      '<span class="rb-row-age">' + esc(a.ago) + '</span>' +
      '<span class="rb-row-sum">' + c.state(L, a.state) + '<span>· ' + inline(a.sum) + '</span></span>' +
      (a.live && !o.noLive ? '<span class="rb-row-live">' + c.live(L, a) + '</span>' : '') + '</div>';
  };
  c.perm = function (L, o) {
    o = o || {}; var s = S[L], a = ag('web', L);
    var cls = 'rb-perm' + (o.compact ? ' rb-perm--compact' : '') + (o.touch ? ' rb-perm--touch' : '');
    return '<section class="' + cls + '" aria-label="' + esc(s.permission) + '"><div class="rb-perm-h">' + glyph('waiting') + '<span>' + s.asks(ltr(a.name), ltr(PERM.tool)) + '</span>' + (o.compact ? '' : '<span class="rb-src">' + esc(a.ago) + '</span>') + '</div>' +
      '<pre class="rb-cmd">' + esc(PERM.cmd) + '<span class="rb-cwd">' + esc(s.inDir === 'in' ? 'in ' : '') + esc(PERM.cwd) + '</span></pre>' +
      '<div class="rb-perm-acts">' + c.btn(s.allowOnce, { primary: true, touch: o.touch }) + c.btn(s.deny, { touch: o.touch }) + c.btn(s.answerTerm, { quiet: true, icon: 'terminal', touch: o.touch }) + '</div>' +
      (o.compact ? '' : '<p class="rb-perm-why">' + esc(s.permWhy) + '</p>') + '</section>';
  };
  c.chip = function (L, f, o) { o = o || {}; return '<button class="rb-chip"' + (o.open ? ' aria-pressed="true"' : ' aria-pressed="false"') + '><span class="rb-chip-ic">' + icon('video', 'rb-i--sm') + '</span><span style="display:grid"><span class="rb-chip-n">' + ltr(f.name) + '</span><span class="rb-chip-m">' + ltr(f.meta) + '</span></span></button>'; };
  c.msg = function (L, kind, text, o) {
    o = o || {}; var s = S[L], meta;
    if (kind === 'mine') meta = '<b>' + esc(s.you) + '</b><span>→ ' + esc(s.lead) + '</span>';
    else if (kind === 'from') meta = '<span class="rb-msg-label">' + icon('room', 'rb-i--sm') + esc(s.fromLead) + '</span>';
    else meta = '<b>' + (o.author ? ltr(o.author) : esc(s.lead)) + '</b><span class="rb-msg-label">' + esc(kind === 'replyLead' ? s.replyLead : s.replyYou) + '</span>';
    var files = o.files ? '<div class="rb-files">' + o.files.map(function (f, i) { return c.chip(L, f, { open: o.openFile === i }); }).join('') + '</div>' : '';
    return '<article class="rb-msg rb-msg--' + (kind === 'mine' ? 'mine' : kind === 'from' ? 'from' : 'reply') + '"><div class="rb-msg-meta">' + meta + '<span>' + esc(o.time || '') + '</span></div><div class="rb-msg-body">' + md(text) + files + '</div></article>';
  };
  c.working = function (L, a) { var s = S[L]; return '<div class="rb-working" role="status">' + glyph('working', 'rb-i--lg') + '<div class="rb-working-x"><span>' + inline(s.workingOn('{' + a.name + '}')) + '</span>' + c.live(L, a) + c.toolog() + '</div></div>'; };
  c.composer = function (L, o) {
    o = o || {}; var s = S[L];
    if (o.off) return '<div class="rb-composer is-off" aria-disabled="true"><div class="rb-composer-why">' + glyph(o.off === 'busy' ? 'working' : 'waiting') + '<span>' + inline(o.off === 'busy' ? s.busy : s.offWaiting('{' + o.name + '}')) + '</span></div></div>';
    var to = o.room ? '<div class="rb-composer-to"><span>' + esc(s.to) + ':</span><span class="rb-to-chip">' + esc(s.lead) + '</span>' + (o.mentions || []).map(function (m) { return '<bdi dir="ltr" class="rb-mention">@' + esc(m) + '</bdi>'; }).join('') + '</div>' : '';
    return '<div class="rb-composer">' + to + '<div class="rb-composer-in">' + esc(o.room ? s.phRoom : s.phAgent + o.name) + '</div><div class="rb-composer-f">' + (o.room ? c.btn(s.mention, { quiet: true, icon: 'at' }) : '') + (o.compact ? '' : '<span class="rb-hint">' + esc(s.hint) + '</span>') + c.btn(s.send, { primary: true, icon: 'send', flip: true, iconOnly: o.compact }) + '</div></div>';
  };
  c.thead = function (L, a, o) {
    o = o || {}; var s = S[L];
    var waiting = a.state === 'waiting';
    var acts = '';
    if (!o.compact) {
      var ic = !o.wide;
      acts = c.btn(s.history, { icon: 'history', quiet: true, iconOnly: ic }) + c.btn(s.newConv, { icon: 'plus', quiet: true, iconOnly: ic }) +
        (a.id === 'lead' ? '' : c.btn(s.interrupt, { icon: 'interrupt', disabled: waiting || a.state !== 'working', why: waiting ? s.intWaiting(a.name) : '' })) +
        '<span class="rb-div"></span>' + c.session(L, { key: o.key && o.wide, short: !o.wide }) + c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true });
    } else {
      acts = c.session(L, { short: true }) + c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true });
    }
    return '<header class="rb-thead"><div class="rb-thead-t"><h2>' + (a.id === 'lead' ? esc(a.name) : ltr(a.name)) + c.state(L, a.state, { chip: true }) + '</h2><div class="rb-thead-sub"><span class="rb-row-role">' + esc(a.role) + ' · ' + ltr(a.model) + '</span>' + c.src(L, a) + '</div></div><div class="rb-thead-acts">' + acts + '</div></header>';
  };
  c.record = function (L, room) { var s = S[L]; return '<div class="rb-record">' + icon('history', 'rb-i--sm') + '<span>' + esc(room ? s.recRoom : s.recAgent) + '</span><a>' + esc(s.recLink) + '</a></div>'; };
  c.video = function (L, f, o) {
    o = o || {};
    return '<div class="rb-video' + (o.tall ? ' rb-video--tall' : '') + '"><div class="rb-video-art"><i></i><b>harbour 2.4</b><span>What’s new · release film</span></div><div class="rb-video-ctl"><span class="rb-play">' + icon('play', 'rb-i--sm') + '</span><span>0:12</span><span class="rb-scrub"></span><span>' + f.len + '</span></div></div>';
  };
  c.panel = function (L, f, o) {
    o = o || {}; var s = S[L];
    return '<aside class="rb-panel" aria-label="' + esc(f.name) + '"' + (o.style ? ' style="' + o.style + '"' : '') + '>' + (o.noHead ? '' : '<div class="rb-panel-h"><span class="rb-chip-ic">' + icon('video', 'rb-i--sm') + '</span><span class="rb-chip-n">' + ltr(f.name) + '</span>' + c.btn(s.close, { icon: 'close', iconOnly: true, quiet: true }) + '</div>') +
      '<div class="rb-panel-b">' + c.video(L, f) +
      '<div class="rb-panel-acts">' + c.btn(s.openComputer, { primary: true, icon: 'folder', block: o.block, touch: o.touch }) + '</div>' +
      '<dl class="rb-dl"><dt>' + esc(s.path) + '</dt><dd>' + ltr(f.path, 'rb-mono') + '</dd><dt>' + esc(s.length) + '</dt><dd>' + ltr(f.len) + '</dd><dt>' + esc(s.size) + '</dt><dd>' + ltr(f.size) + '</dd><dt>' + esc(s.madeBy) + '</dt><dd>' + ltr('studio') + '</dd><dt>' + esc(s.inReply) + '</dt><dd>' + esc(s.replyAt) + '</dd></dl>' +
      '<p class="rb-panel-note">' + esc(s.fileNote) + '</p></div></aside>';
  };
  c.term = function (who) {
    if (who === 'web') return '<pre class="rb-term"><span class="w">Bash command</span>\n\n  npx playwright test e2e/screenshots.spec.ts\n    --update-snapshots\n  <span class="d">Refresh the release screenshots</span>\n\n<span class="w">Do you want to proceed?</span>\n<span class="a">❯ 1. Yes</span>\n  2. Yes, and don’t ask again for npx playwright\n  3. No, and tell Claude what to do differently\n\n<span class="d">Esc to cancel</span></pre>';
    return '<pre class="rb-term"><span class="a">⏺</span> Read(CHANGELOG.md)\n  <span class="d">⎿  Read 212 lines</span>\n<span class="a">⏺</span> Grep("2.4.0", path: "src/")\n  <span class="d">⎿  Found 3 matches</span>\n<span class="a">⏺</span> Bash(uv run pytest tests/test_version.py -q)\n  <span class="d">⎿  Running…</span>\n\n<span class="w">✻</span> Checking version strings… <span class="d">(3m 12s · esc to interrupt)</span>\n\n<span class="d">&gt;</span> <span class="c"></span></pre>';
  };
  c.tile = function (L, a, o) {
    o = o || {}; var s = S[L];
    var cls = 'rb-tile' + (o.sel ? ' is-sel' : '') + (a.state === 'waiting' ? ' rb-tile--waiting' : '') + (o.mini ? ' rb-tile--mini' : '');
    var body = o.mini ? '<span class="rb-tile-role">' + c.state(L, a.state) + '</span>' + (a.live ? c.live(L, a) : '') :
      '<span class="rb-tile-role"><span>' + esc(a.role) + '</span>·' + ltr(a.model) + '</span><span>' + c.state(L, a.state) + '</span>' + (a.live ? c.live(L, a) + c.toolog() : '<p class="rb-tile-last">' + inline(a.sum) + '</p>') +
      '<span class="rb-src">' + ltr(a.src) + '</span>' +
      '<div class="rb-tile-acts">' + c.btn(s.openThread, { icon: 'room' }) + c.session(L, { iconOnly: true }) + '</div>';
    return '<article class="' + cls + '"><div class="rb-tile-h">' + glyph(a.state) + '<b>' + ltr(a.name) + '</b><span class="rb-row-age">' + esc(a.ago) + '</span></div>' + body + '</article>';
  };
  c.wchip = function (L, a) { return '<span class="rb-wchip' + (a.state === 'waiting' ? ' is-attn' : '') + '">' + glyph(a.state) + '<b>' + (a.id === 'lead' ? esc(a.name) : ltr(a.name)) + '</b><span>' + esc(S[L].st[a.state]) + '</span>' + (a.live ? '<span class="rb-src">' + esc(S[L].tools(a.live.n)) + '</span>' : '<span class="rb-src">' + esc(a.ago) + '</span>') + '</span>'; };

  // ---------------------------------------------------------------- shared screen parts
  function screen(L, w, h, inner, phone) { return '<div class="rb rb-screen' + (phone ? ' rb-screen--phone' : '') + '" dir="' + (L === 'ar' ? 'rtl' : 'ltr') + '" lang="' + L + '" style="inline-size:' + w + 'px;block-size:' + h + 'px">' + inner + '</div>'; }
  function top(L, o) {
    o = o || {}; var s = S[L];
    return '<div class="rb-top">' + MARK + '<span class="rb-proj">' + ltr('harbour') + icon('down', 'rb-i--sm') + '</span>' +
      '<span class="rb-needs-pill">' + glyph('waiting') + esc(s.needs2) + '</span>' +
      '<span class="rb-src">' + ltr('lighthouse') + ': ' + esc(s.elsewhere) + '</span>' +
      '<span class="rb-searchbox">' + icon('search', 'rb-i--sm') + '<span>' + esc(s.searchConv) + '</span><span class="rb-kbd" dir="ltr">⌘K</span></span><span class="rb-avatar">O</span></div>';
  }
  function stage(title, sub, inner) { return '<div class="rb rb-stage"><div class="rb-stage-h"><h3>' + esc(title) + '</h3><p>' + esc(sub) + '</p></div>' + inner + '</div>'; }
  function phones(L, frames) {
    return '<div class="rb-phones">' + frames.map(function (f) { return '<div class="rb-phone-cap"><p>' + esc(f[0]) + '</p>' + screen(L, 390, 844, '<div class="rb-statusbar"><span>9:41</span><span>●●● ▮</span></div>' + f[1], true) + '</div>'; }).join('') + '</div>';
  }
  function pbar(L, o) {
    var s = S[L];
    var lead = o.back ? c.btn(s.back, { icon: 'back', iconOnly: true, quiet: true, touch: true, flip: true }) : '<span style="padding-inline:8px;display:flex">' + MARK + '</span>';
    var t = '<div class="rb-pbar-t"><b>' + o.title + (o.state ? c.state(L, o.state) : '') + '</b>' + (o.sub ? '<span class="rb-src">' + o.sub + '</span>' : '') + '</div>';
    return '<div class="rb-pbar">' + lead + t + (o.right || '') + '</div>';
  }
  function ptabs(L, sel, labels) {
    var s = S[L], ic = ['flag', 'team', 'room', 'search'];
    labels = labels || [s.needsYou, s.team, s.lead, s.search];
    return '<nav class="rb-ptabs">' + labels.map(function (l, i) { return '<span class="rb-ptab"' + (i === sel ? ' aria-selected="true"' : '') + '>' + icon(ic[i]) + (i === 0 ? '<span class="rb-count">2</span>' : '') + '<span>' + esc(l) + '</span></span>'; }).join('') + '</nav>';
  }
  function needsRows(L) {
    var s = S[L];
    return '<div class="rb-row">' + glyph('ready') + '<span class="rb-row-name"><b>' + ltr('studio') + '</b><span class="rb-row-role">' + esc(s.newReply) + '</span></span><span class="rb-row-age">' + esc(ag('studio', L).ago) + '</span><span class="rb-row-sum"><span>' + inline(ag('studio', L).sum) + '</span></span></div>';
  }
  function leadLog(L, o) {
    o = o || {}; var m = MSG[L];
    return c.msg(L, 'mine', m.you1, { time: '09:12' }) + c.msg(L, 'replyYou', m.lead1, { time: '09:13' }) + c.msg(L, 'replyYou', m.lead2, { time: '09:31', files: o.oneFile ? [FILES[0]] : FILES, openFile: o.open ? 0 : -1 });
  }
  function leadThread(L, o) {
    o = o || {}; var a = ag('lead', L);
    return c.thead(L, a, { key: true, wide: o.wide }) + c.record(L, true) + '<div class="rb-log' + (o.doc ? ' rb-log--doc' : '') + '">' + leadLog(L, o) + '</div>' + c.composer(L, { room: true, mentions: ['studio'] });
  }
  function apiThread(L, o) {
    o = o || {}; var a = ag('api', L);
    return c.thead(L, a, { key: true }) + c.record(L, false) + '<div class="rb-log">' + c.msg(L, 'from', MSG[L].apiReq, { time: '09:14' }) + c.working(L, a) + '</div>' + c.composer(L, { off: 'busy' });
  }
  function webThread(L, o) {
    o = o || {}; var a = ag('web', L);
    return c.thead(L, a, { key: true }) + c.record(L, false) + '<div class="rb-log">' + c.msg(L, 'from', MSG[L].webReq, { time: '09:14' }) + c.perm(L) + '</div>' + c.composer(L, { off: 'waiting', name: 'web' });
  }
  function ctxLive(L, who) {
    var s = S[L], a = ag(who, L);
    return '<div class="rb-ctx-h">' + glyph(a.state) + '<span>' + esc(s.liveSession) + ' · </span>' + ltr(a.name) + '</div><div class="rb-ctx-b">' + c.term(who) + c.session(L, { block: true }) +
      '<dl class="rb-dl"><dt>' + esc(s.thisTurn) + '</dt><dd>' + esc(s.onReq) + '</dd><dt>' + esc(s.started) + '</dt><dd>' + ltr('09:14') + '</dd><dt>' + esc(S[L].session) + '</dt><dd>' + ltr('tmux · rub-harbour:' + a.name) + '</dd><dt>' + esc(s.path) + '</dt><dd>' + ltr('~/code/harbour/' + a.name, 'rb-mono') + '</dd></dl></div>';
  }
  function railLinks(L) { var s = S[L]; return '<div class="rb-pane-f"><span class="rb-link">' + icon('history', 'rb-i--sm') + esc(s.allConv) + '</span><span class="rb-link">' + icon('search', 'rb-i--sm') + esc(s.search) + '</span><span class="rb-link">' + icon('sliders', 'rb-i--sm') + esc(s.settings) + '</span></div>'; }

  // ---------------------------------------------------------------- Direction A — Bridge
  function bridgeRail(L, cur, o) {
    o = o || {}; var s = S[L];
    return '<nav class="rb-pane">' +
      '<div class="rb-filters"><span class="rb-filter" aria-pressed="true">' + esc(s.all) + '</span><span class="rb-filter">' + esc(s.st.working) + '</span><span class="rb-filter">' + esc(s.needsYou) + '</span></div>' +
      '<div class="rb-pane-b"><div class="rb-sec">' + glyph('waiting') + esc(s.needsYou) + '<span class="rb-count">2</span></div>' +
      '<div style="padding:0 4px 4px">' + c.perm(L, { compact: true }) + '</div>' + needsRows(L) +
      '<div class="rb-sec">' + icon('room', 'rb-i--sm') + esc(s.lead) + '</div>' + c.row(L, ag('lead', L), { lead: true, current: cur === 'lead' }) +
      '<div class="rb-sec">' + icon('team', 'rb-i--sm') + esc(s.agents) + ' · 6</div>' +
      ORDER.map(function (id) { return c.row(L, ag(id, L), { current: cur === id }); }).join('') + '</div>' + railLinks(L) + '</nav>';
  }
  function bridgeDesktop(L) {
    return screen(L, 1440, 900, top(L) + '<div class="rb-cols" style="grid-template-columns:320px minmax(0,1fr) 400px">' + bridgeRail(L, 'api') + '<main class="rb-pane">' + apiThread(L) + '</main><aside class="rb-pane">' + ctxLive(L, 'api') + '</aside></div>');
  }
  function bridgeWide(L) {
    return screen(L, 2000, 1125, top(L) + '<div class="rb-cols" style="grid-template-columns:340px minmax(0,1fr) 760px">' + bridgeRail(L, 'lead') + '<main class="rb-pane">' + leadThread(L, { open: true, wide: true }) + '</main>' + c.panel(L, FILES[0]) + '</div>');
  }
  function bridgePhones(L) {
    var s = S[L];
    var team = pbar(L, { title: ltr('harbour') + icon('down', 'rb-i--sm'), right: '<span class="rb-needs-pill">' + glyph('waiting') + '2</span>' + c.btn(s.search, { icon: 'search', iconOnly: true, quiet: true, touch: true }) }) +
      '<div class="rb-pbody"><div class="rb-pane-b" style="padding:4px 8px"><div class="rb-sec">' + glyph('waiting') + esc(s.needsYou) + '<span class="rb-count">2</span></div>' + c.row(L, ag('web', L)) + needsRows(L) +
      '<div class="rb-sec">' + icon('room', 'rb-i--sm') + esc(s.lead) + '</div>' + c.row(L, ag('lead', L), { lead: true }) +
      '<div class="rb-sec">' + icon('team', 'rb-i--sm') + esc(s.agents) + '</div>' + ['api', 'app', 'infra', 'docs'].map(function (id) { return c.row(L, ag(id, L)); }).join('') + '</div></div>' + ptabs(L, 1);
    var strip = '<div class="rb-watch" style="padding:6px 10px">' + ['api', 'web', 'studio', 'infra'].map(function (id) { return '<span class="rb-wchip">' + glyph(ag(id, L).state) + '<b>' + ltr(id) + '</b></span>'; }).join('') + '</div>';
    var lead = pbar(L, { back: true, title: esc(s.lead), state: 'ready', sub: ltr('Claude Code (Stop)') + ' · ' + esc(ag('lead', L).ago), right: c.session(L, { iconOnly: true, touch: true }) + c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true, touch: true }) }) + strip +
      '<div class="rb-pbody"><div class="rb-log">' + leadLog(L, { oneFile: true }) + '</div>' + c.composer(L, { room: true, compact: true }) + '</div>';
    var web = pbar(L, { back: true, title: ltr('web'), state: 'waiting', sub: ltr('PermissionRequest') + ' · ' + esc(ag('web', L).ago), right: c.session(L, { iconOnly: true, touch: true }) + c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true, touch: true }) }) +
      '<div class="rb-pbody"><div class="rb-log">' + c.msg(L, 'from', MSG[L].webReq, { time: '09:14' }) + c.perm(L, { touch: true }) + '</div>' + c.composer(L, { off: 'waiting', name: 'web' }) + '</div>';
    var vid = pbar(L, { back: true, title: ltr('studio'), state: 'ready', right: c.session(L, { iconOnly: true, touch: true }) }) +
      '<div class="rb-pbody"><div class="rb-log">' + c.msg(L, 'replyLead', MSG[L].studio1, { author: 'studio', time: '09:29', files: [FILES[0]], openFile: 0 }) + '</div></div>' +
      '<div class="rb-scrim"></div><div class="rb-sheet" style="block-size:80%"><div class="rb-grab"></div>' + c.panel(L, FILES[0], { block: true, touch: true, style: 'border:0;flex:1' }) + '</div>';
    return phones(L, [[s.team, team], [s.lead, lead], [s.permission, web], [s.openComputer, vid]]);
  }

  // ---------------------------------------------------------------- Direction B — Deck
  function deckLead(L, o) {
    o = o || {}; var a = ag('lead', L), s = S[L];
    return '<main class="rb-pane">' + c.thead(L, a, { compact: true }) + c.record(L, true) + '<div class="rb-log">' + leadLog(L, o) + '</div>' + c.composer(L, { room: true, mentions: ['studio'], compact: true }) + '</main>';
  }
  function deckGrid(L, cols, o) {
    o = o || {}; var s = S[L];
    return '<section class="rb-pane rb-pane--bg"><div class="rb-band"><div class="rb-band-h">' + glyph('waiting') + esc(s.needsYou) + '<span class="rb-count">2</span></div><div style="display:grid;grid-template-columns:' + (cols > 2 ? '1.4fr 1fr' : '1fr') + ';gap:10px;align-items:start">' + c.perm(L, { compact: true }) + '<div class="rb-tile" style="padding:10px">' + needsRows(L) + '</div></div></div>' +
      '<div class="rb-sec" style="padding-inline:16px">' + icon('team', 'rb-i--sm') + esc(s.teamCount) + '</div>' +
      '<div class="rb-deck" style="grid-template-columns:repeat(' + cols + ',minmax(0,1fr));padding-block-start:0">' + ORDER.map(function (id) { return c.tile(L, ag(id, L), { sel: id === o.sel }); }).join('') + '</div></section>';
  }
  function deckDesktop(L) { return screen(L, 1440, 900, top(L) + '<div class="rb-cols" style="grid-template-columns:480px minmax(0,1fr)">' + deckLead(L) + deckGrid(L, 3, { sel: 'api' }) + '</div>'); }
  function deckWide(L) { return screen(L, 2000, 1125, top(L) + '<div class="rb-cols" style="grid-template-columns:540px minmax(0,1fr) 700px">' + deckLead(L, { open: true }) + deckGrid(L, 2) + c.panel(L, FILES[0]) + '</div>'); }
  function deckPhones(L) {
    var s = S[L];
    var bar = pbar(L, { title: ltr('harbour') + icon('down', 'rb-i--sm'), right: c.btn(s.search, { icon: 'search', iconOnly: true, quiet: true, touch: true }) });
    var team = bar + '<div class="rb-pbody"><div class="rb-band"><div class="rb-band-h">' + glyph('waiting') + esc(s.needsYou) + '<span class="rb-count">2</span></div>' + c.wchip(L, ag('web', L)) + '</div>' +
      '<div class="rb-deck" style="grid-template-columns:1fr 1fr;padding:10px;gap:8px">' + ['api', 'web', 'studio', 'app', 'infra', 'docs'].map(function (id) { return c.tile(L, ag(id, L), { mini: true, sel: id === 'api' }); }).join('') + '</div>' +
      '<div style="padding:0 10px">' + c.tile(L, ag('api', L), { sel: true }) + '</div></div>' + ptabs(L, 1, [s.needsYou, s.team, s.lead, s.search]);
    var strip = '<div class="rb-strip">' + ['api', 'web', 'studio', 'infra'].map(function (id) { return c.tile(L, ag(id, L), { mini: true }); }).join('') + '</div>';
    var lead = bar + strip + '<div class="rb-pbody"><div class="rb-log">' + leadLog(L, { oneFile: true }) + '</div>' + c.composer(L, { room: true, compact: true }) + '</div>' + ptabs(L, 2);
    var permSheet = bar + '<div class="rb-pbody">' + strip + '</div><div class="rb-scrim"></div><div class="rb-sheet" style="block-size:88%"><div class="rb-grab"></div>' +
      '<div class="rb-pbar" style="border:0">' + '<div class="rb-pbar-t"><b>' + ltr('web') + c.state(L, 'waiting') + '</b><span class="rb-src">' + ltr('PermissionRequest') + ' · ' + esc(ag('web', L).ago) + '</span></div>' + c.btn(s.close, { icon: 'close', iconOnly: true, quiet: true, touch: true }) + '</div>' +
      '<div class="rb-log">' + c.msg(L, 'from', MSG[L].webReq, { time: '09:14' }) + c.perm(L, { touch: true }) + c.session(L, { block: true, touch: true, short: true }) + '</div></div>';
    var vid = bar + strip + '<div class="rb-pbody"><div class="rb-log">' + leadLog(L, { oneFile: true, open: true }) + '</div></div><div class="rb-scrim"></div><div class="rb-sheet" style="block-size:74%"><div class="rb-grab"></div>' + c.panel(L, FILES[0], { block: true, touch: true, style: 'border:0;flex:1' }) + '</div>';
    return phones(L, [[s.team, team], [s.lead, lead], [s.permission, permSheet], [s.openComputer, vid]]);
  }

  // ---------------------------------------------------------------- Direction C — Queue
  function watch(L) { var s = S[L]; return '<div class="rb-watch"><span class="rb-watch-k">' + esc(s.teamCount) + '</span>' + ['lead'].concat(ORDER).map(function (id) { return c.wchip(L, ag(id, L)); }).join('') + '</div>'; }
  function qitem(L, st, kind, title, proj, ago, o) {
    o = o || {};
    return '<div class="rb-qi' + (o.cur ? ' is-current' : '') + (st === 'waiting' ? ' rb-qi--attn' : '') + '">' + glyph(st) + '<span class="rb-qi-k">' + kind + '</span><span class="rb-row-age">' + esc(ago) + '</span><span class="rb-qi-t">' + title + '</span>' + (proj ? '<span class="rb-qi-p">' + proj + '</span>' : '') + (o.live ? '<span class="rb-qi-p">' + o.live + '</span>' : '') + '</div>';
  }
  function queueList(L, cur) {
    var s = S[L];
    return '<nav class="rb-pane"><div class="rb-pane-b"><div class="rb-sec">' + glyph('waiting') + esc(s.needsYou) + '<span class="rb-count">3</span></div>' +
      qitem(L, 'waiting', esc(s.permission) + ' · ' + ltr('Bash'), inline(s.asks('{web}', '{Bash}')), ltr('harbour'), ag('web', L).ago, { cur: cur === 'web' }) +
      qitem(L, 'ready', esc(s.newReply), esc(s.leadItem), ltr('harbour'), ag('lead', L).ago, { cur: cur === 'lead' }) +
      qitem(L, 'waiting', esc(s.permission) + ' · ' + ltr('Bash'), inline(s.lighthouseItem.replace('ios', '{ios}').replace('Bash', '{Bash}')), ltr('lighthouse'), '6 min', {}) +
      '<div class="rb-sec">' + glyph('working') + esc(s.runningNow) + '</div>' +
      qitem(L, 'working', ltr('api'), inline(ag('api', L).sum), '', ag('api', L).ago, { live: c.live(L, ag('api', L)) }) +
      '<div class="rb-sec">' + esc(s.quiet) + '</div>' + ['studio', 'app', 'infra', 'docs'].map(function (id) { return c.row(L, ag(id, L), { noLive: true }); }).join('') + '</div>' +
      '<div class="rb-keys">' + s.keys.map(function (k) { return '<span>' + esc(k) + '</span>'; }).join('') + '</div></nav>';
  }
  function queueItemPerm(L, o) {
    o = o || {}; var s = S[L], a = ag('web', L);
    return '<div class="rb-item-h"><span class="rb-qi-k" style="color:var(--attention)">' + glyph('waiting') + esc(s.permission) + ' · ' + ltr('harbour') + ' · ' + esc(s.oneOf) + '</span><h2>' + s.asks(ltr('web'), ltr('Bash')) + '</h2>' + c.src(L, a) + '</div>' +
      '<div class="rb-log rb-log--doc" style="padding-block-start:4px">' + c.perm(L, { touch: o.touch }) + c.msg(L, 'from', MSG[L].webReq, { time: '09:14' }) + '</div>';
  }
  function queueDesktop(L) {
    var s = S[L];
    return screen(L, 1440, 900, top(L) + watch(L) + '<div class="rb-cols" style="grid-template-columns:380px minmax(0,1fr) 420px">' + queueList(L, 'web') +
      '<main class="rb-pane">' + queueItemPerm(L) + c.composer(L, { off: 'waiting', name: 'web' }) + '</main><aside class="rb-pane">' + ctxLive(L, 'web') + '</aside></div>');
  }
  function queueWide(L) {
    return screen(L, 2000, 1125, top(L) + watch(L) + '<div class="rb-cols" style="grid-template-columns:400px minmax(0,1fr) 760px">' + queueList(L, 'lead') + '<main class="rb-pane">' + leadThread(L, { open: true, doc: true, wide: true }) + '</main>' + c.panel(L, FILES[0]) + '</div>');
  }
  function queuePhones(L) {
    var s = S[L];
    var bar = pbar(L, { title: ltr('harbour') + icon('down', 'rb-i--sm'), right: c.btn(s.search, { icon: 'search', iconOnly: true, quiet: true, touch: true }) });
    var w = '<div class="rb-watch" style="padding:6px 10px">' + ['lead', 'api', 'web', 'studio', 'infra'].map(function (id) { var a = ag(id, L); return '<span class="rb-wchip' + (a.state === 'waiting' ? ' is-attn' : '') + '">' + glyph(a.state) + '<b>' + (id === 'lead' ? esc(a.name) : ltr(id)) + '</b></span>'; }).join('') + '</div>';
    var home = bar + w + '<div class="rb-pbody">' + queueList(L, '').replace(/<div class="rb-keys">[\s\S]*?<\/div><\/nav>/, '</nav>') + '</div>' + ptabs(L, 0, [s.queue, s.team, s.lead, s.search]);
    var perm = pbar(L, { back: true, title: esc(s.oneOf), right: c.btn(s.back, { icon: 'back', iconOnly: true, quiet: true, touch: true, flip: true }) + c.btn('next', { icon: 'fwd', iconOnly: true, quiet: true, touch: true, flip: true }) }) +
      '<div class="rb-pbody">' + queueItemPerm(L, { touch: true }).replace('rb-log rb-log--doc', 'rb-log') + '<div style="padding:0 12px 12px">' + c.session(L, { block: true, touch: true, short: true }) + '</div></div>';
    var lead = pbar(L, { back: true, title: esc(s.lead), state: 'ready', sub: ltr('Claude Code (Stop)') + ' · ' + esc(ag('lead', L).ago), right: c.session(L, { iconOnly: true, touch: true }) + c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true, touch: true }) }) +
      '<div class="rb-pbody"><div class="rb-log">' + leadLog(L, { oneFile: true }) + '</div>' + c.composer(L, { room: true, compact: true }) + '</div>';
    var vid = pbar(L, { back: true, title: ltr(FILES[0].name), right: c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true, touch: true }) }) + '<div class="rb-pbody">' + c.panel(L, FILES[0], { noHead: true, block: true, touch: true, style: 'border:0;flex:1' }) + '</div>';
    return phones(L, [[s.queue, home], [s.permission, perm], [s.lead, lead], [s.openComputer, vid]]);
  }

  // ---------------------------------------------------------------- export
  var dir = {
    a: { name: 'Bridge', desktop: bridgeDesktop, wide: bridgeWide, phones: bridgePhones },
    b: { name: 'Deck', desktop: deckDesktop, wide: deckWide, phones: deckPhones },
    c: { name: 'Queue', desktop: queueDesktop, wide: queueWide, phones: queuePhones }
  };
  window.Rubban = { S: S, ag: ag, MSG: MSG, FILES: FILES, c: c, dir: dir, stage: stage, screen: screen, glyph: glyph, icon: icon, md: md, inline: inline,
    esc: esc, ltr: ltr, IC: IC, MARK: MARK, ORDER: ORDER, parts: { top: top, phones: phones, pbar: pbar, ptabs: ptabs, needsRows: needsRows, leadLog: leadLog, ctxLive: ctxLive, railLinks: railLinks },
    mount: function (el, html) { (typeof el === 'string' ? document.getElementById(el) : el).innerHTML = html; } };
})();

/* Sample: the chosen design plus ideas borrowed from similar tools, each marked "Proposed".
   window.Rubban.sample.{thread, deck, phones} — placeholders only, nothing here is decided. */
(function () {
  'use strict';
  var R = window.Rubban, c = R.c, esc = R.esc, ltr = R.ltr, glyph = R.glyph, icon = R.icon, P = R.parts;
  R.IC.image = '<rect x="3.5" y="5" width="17" height="14" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="M20.5 16l-5-5-8.5 8"/>';
  R.IC.help = '<circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.5a2.5 2.5 0 1 1 3.4 2.3c-.6.3-1 .8-1 1.5v.4M12 16.6v.1"/>';
  R.IC.bolt = '<path d="M13 3L5 13.5h6L10 21l8-10.5h-6z"/>';
  R.IC.pr = '<circle cx="6" cy="6" r="2.2"/><circle cx="6" cy="18" r="2.2"/><circle cx="18" cy="18" r="2.2"/><path d="M6 8.2v7.6M18 15.8V10a3 3 0 0 0-3-3h-3.5M13.5 4.5L11.5 7l2 2.5"/>';
  R.IC.book = '<path d="M5 4.5h10a3 3 0 0 1 3 3v12H8a3 3 0 0 1-3-3z M5 16.5a3 3 0 0 1 3-3h10"/>';
  R.IC.retry = '<path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3"/><path d="M4.5 4v4h4"/>';
  R.IC.check = '<path d="M5 12.5l4.5 4.5L19 7.5"/>';
  R.IC.cross = '<path d="M7 7l10 10M17 7L7 17"/>';

  var T = {
    en: {
      proposed: 'Proposed', legend: 'Dashed blue outline = proposed addition, placeholder only. Its tag names where it would land.',
      effort: 'effort', ctx: function (p, a, b) { return 'Context ' + p + '% · ' + a + ' of ' + b; },
      saved: 'Saved prompts', p1: 'Run the tests', p2: 'Summarise what changed', p3: 'Open a PR', pNew: 'New',
      attach: 'Attach image', shot: 'screenshot-0931.png',
      rate: 'Rate-limited', resets: 'resets 14:05', retry: 'Retry',
      retryNote: function (n) { return 'Retry sends “continue” to ' + n + ' when you press it. Rubban never retries on its own.'; },
      tabs: ['Live session', 'PRs & CI', 'Memory'],
      pr1: 'Promo video page', pr1s: 'Checks passing', pr1r: '1 review', pr2: 'Bump to 2.4', pr2s: 'Checks failing · e2e', pr2r: 'No reviews',
      prNote: 'Read through your own gh on this computer. Nothing is sent anywhere new.',
      ask: 'Ask Rubban', askSub: 'A session that has read Rubban’s docs', help: 'Help',
      select: 'Select', selected: '3 selected', start3: 'Start 3', cancel: 'Cancel',
      notes: 'Add a note on the frame', noteTxt: 'Logo too small here', send: 'Send notes to studio',
      jump: 'Jump to agent', rateSrc: 'session screen',
      askQ: 'How do I let a member use plan mode only?', askA: 'Start its conversation with **Plan first** (New conversation → Plan first). The plan shows in the thread; approving it stays in the session.',
      tagUsage: 'needs research', tagNew: 'new spec'
    },
    ar: {
      proposed: 'مقترح', legend: 'الإطار الأزرق المتقطع = إضافة مقترحة، للعرض فقط. ويذكر وسمها أين ستُضاف.',
      effort: 'الجهد', ctx: function (p, a, b) { return 'السياق ' + p + '% · ' + a + ' من ' + b; },
      saved: 'رسائل محفوظة', p1: 'شغّل الاختبارات', p2: 'لخّص ما تغيّر', p3: 'افتح طلب دمج', pNew: 'جديدة',
      attach: 'أرفق صورة', shot: 'screenshot-0931.png',
      rate: 'بلغ حدّ الاستخدام', resets: 'يُستأنف 14:05', retry: 'أعد المحاولة',
      retryNote: function (n) { return 'يرسل زر إعادة المحاولة كلمة continue إلى ' + n + ' حين تضغطه، ولا يعيد ربّان المحاولة من تلقاء نفسه.'; },
      tabs: ['الجلسة المباشرة', 'طلبات الدمج والفحوص', 'الذاكرة'],
      pr1: 'صفحة الفيديو الترويجي', pr1s: 'الفحوص ناجحة', pr1r: 'مراجعة واحدة', pr2: 'رفع الإصدار إلى 2.4', pr2s: 'الفحوص فاشلة · e2e', pr2r: 'لا مراجعات',
      prNote: 'تُقرأ عبر gh الخاص بك على هذا الحاسوب، ولا يُرسل شيء إلى أي جهة جديدة.',
      ask: 'اسأل ربّان', askSub: 'جلسة قرأت توثيق ربّان', help: 'المساعدة',
      select: 'تحديد', selected: '3 محددة', start3: 'شغّل 3', cancel: 'إلغاء',
      notes: 'أضف ملاحظة على الإطار', noteTxt: 'الشعار صغير هنا', send: 'أرسل الملاحظات إلى studio',
      jump: 'انتقل إلى الوكيل', rateSrc: 'شاشة الجلسة',
      askQ: 'كيف أجعل عضوًا يعمل في وضع التخطيط فقط؟', askA: 'ابدأ محادثته بخيار **التخطيط أولًا** (محادثة جديدة ← التخطيط أولًا). تظهر الخطة في المحادثة، وتبقى الموافقة عليها داخل الجلسة.',
      tagUsage: 'يحتاج بحثًا', tagNew: 'مواصفة جديدة'
    }
  };
  var EFF = { lead: 'high', api: 'medium', web: 'medium', studio: 'high', app: 'low', infra: 'low', docs: 'low' };
  var KEYS = { lead: '0', api: '1', web: '2', studio: '3', app: '4', infra: '5', docs: '6' };

  function ph(L, where, inner, o) {
    o = o || {};
    return '<div class="rb-ph' + (o.inline ? ' rb-ph--inline' : '') + (o.inside ? ' rb-ph--in' : '') + '"' + (o.style ? ' style="' + o.style + '"' : '') + '><span class="rb-ph-tag">' + esc(T[L].proposed) + ' · ' + esc(where) + '</span>' + inner + '</div>';
  }
  function idDot(id) { return '<i class="rb-id" style="background:var(--id-' + id + ')" aria-hidden="true"></i>'; }
  function meter(L, pct, a, b) { return '<span class="rb-meter"><span class="rb-meter-t">' + esc(T[L].ctx(pct, a, b)) + '</span><span class="rb-meter-b" style="--p:' + pct + '%"></span></span>'; }
  function kbd(id) { return '<span class="rb-kbd" dir="ltr">⌘' + KEYS[id] + '</span>'; }

  function row(L, id, o) {
    o = o || {}; var a = R.ag(id, L), t = T[L];
    var sum = o.rate ? '<span class="rb-row-sum"><span class="rb-state is-waiting">' + glyph('stale') + '<span>' + esc(t.rate) + '</span></span><span>· ' + esc(t.resets) + '</span></span>'
      : '<span class="rb-row-sum">' + c.state(L, a.state) + '<span>· ' + R.inline(a.sum) + '</span></span>';
    return '<div class="rb-row' + (o.current ? ' is-current' : '') + (id === 'lead' ? ' rb-row--lead' : '') + '">' + glyph(a.state) +
      '<span class="rb-row-name">' + idDot(id) + '<b>' + (id === 'lead' ? esc(a.name) : ltr(a.name)) + '</b><span class="rb-row-role">' + ltr(a.model + ' · ' + EFF[id]) + '</span></span>' +
      '<span class="rb-row-age">' + (o.keys ? kbd(id) + ' ' : '') + esc(a.ago) + '</span>' + sum +
      (a.live ? '<span class="rb-row-live">' + c.live(L, a) + '</span>' : '') +
      (o.rate ? '<span class="rb-row-live">' + c.btn(t.retry, { icon: 'retry' }) + '</span>' : '') + '</div>';
  }
  function savedPrompts(L) {
    var t = T[L];
    return '<div class="rb-prompts"><span class="rb-prompts-k">' + icon('bolt', 'rb-i--sm') + esc(t.saved) + '</span>' + [t.p1, t.p2, t.p3].map(function (p) { return '<button class="rb-pchip">' + esc(p) + '</button>'; }).join('') + '<button class="rb-pchip rb-pchip--new">' + icon('plus', 'rb-i--sm') + esc(t.pNew) + '</button></div>';
  }
  function composer(L, o) {
    o = o || {}; var s = R.S[L], t = T[L];
    var to = o.room ? '<div class="rb-composer-to"><span>' + esc(s.to) + ':</span><span class="rb-to-chip">' + esc(s.lead) + '</span><bdi dir="ltr" class="rb-mention">@studio</bdi></div>' : '';
    var att = ph(L, '006', '<span class="rb-attach">' + '<span class="rb-thumb"></span><span><b>' + ltr(t.shot) + '</b><br><span class="rb-src">' + ltr('412 KB') + '</span></span>' + c.btn(s.close, { icon: 'close', iconOnly: true, quiet: true }) + '</span>', { inline: true });
    return '<div class="rb-composer">' + to + ph(L, '006', savedPrompts(L), { style: 'margin-block:2px' }) + att +
      '<div class="rb-composer-in">' + esc(o.room ? s.phRoom : s.phAgent + o.name) + '</div><div class="rb-composer-f">' + (o.room ? c.btn(s.mention, { quiet: true, icon: 'at', iconOnly: o.compact }) : '') +
      ph(L, '006', c.btn(t.attach, { quiet: true, icon: 'image', iconOnly: o.compact }), { inline: true }) +
      (o.compact ? '' : '<span class="rb-hint">' + esc(s.hint) + '</span>') + c.btn(s.send, { primary: true, icon: 'send', flip: true, iconOnly: o.compact }) + '</div></div>';
  }
  function thead(L, id, o) {
    o = o || {}; var a = R.ag(id, L), s = R.S[L];
    var acts = c.btn(s.history, { icon: 'history', quiet: true, iconOnly: true }) + c.btn(s.newConv, { icon: 'plus', quiet: true, iconOnly: true }) + c.btn(s.interrupt, { icon: 'interrupt', disabled: a.state !== 'working' }) + '<span class="rb-div"></span>' + c.session(L, { short: true }) + c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true });
    return '<header class="rb-thead"><div class="rb-thead-t"><h2>' + idDot(id) + (id === 'lead' ? esc(a.name) : ltr(a.name)) + c.state(L, a.state, { chip: true }) + '</h2><div class="rb-thead-sub"><span class="rb-row-role">' + esc(a.role) + ' · ' + ltr(a.model) + ' · ' + esc(T[L].effort) + ' ' + ltr(EFF[id]) + '</span>' + c.src(L, a) + (o.meter ? ph(L, T[L].tagUsage, meter(L, 61, '122k', '200k'), { inline: true, style: 'margin-inline-start:8px' }) : '') + '</div></div><div class="rb-thead-acts">' + acts + '</div></header>';
  }
  function rail(L, cur) {
    var s = R.S[L], t = T[L];
    return '<nav class="rb-pane"><div class="rb-filters"><span class="rb-filter" aria-pressed="true">' + esc(s.all) + '</span><span class="rb-filter">' + esc(s.st.working) + '</span><span class="rb-filter">' + esc(s.needsYou) + '</span></div>' +
      '<div class="rb-pane-b"><div class="rb-sec">' + glyph('waiting') + esc(s.needsYou) + '<span class="rb-count">2</span></div><div style="padding:0 4px 4px">' + c.perm(L, { compact: true }) + '</div>' +
      '<div class="rb-sec">' + icon('room', 'rb-i--sm') + esc(s.lead) + '</div>' + row(L, 'lead', { keys: true }) +
      '<div class="rb-sec">' + icon('team', 'rb-i--sm') + esc(s.agents) + ' · 6' + ph(L, '005', '<span class="rb-src">' + esc(t.jump) + ' ⌘1–6</span>', { inline: true, style: 'margin-inline-start:auto' }) + '</div>' +
      ['api', 'studio', 'app', 'infra'].map(function (id) { return id === 'app' ? ph(L, '005', row(L, 'app', { rate: true, keys: true })) : row(L, id, { current: id === cur, keys: true }); }).join('') + '</div>' +
      '<div class="rb-pane-f">' + ph(L, T[L].tagNew, '<div class="rb-ask">' + icon('help') + '<span><b>' + esc(t.ask) + '</b><br><span class="rb-src">' + esc(t.askSub) + '</span></span></div>') + '</div></nav>';
  }
  function prs(L) {
    var t = T[L];
    function pr(n, title, ok, st, rv) { return '<div class="rb-pr">' + icon('pr', 'rb-i--sm') + '<span class="rb-pr-t"><b>' + ltr('#' + n) + '</b> ' + esc(title) + '</span><span class="rb-state ' + (ok ? 'is-ready' : 'is-error') + '">' + icon(ok ? 'check' : 'cross', 'rb-i--sm') + '<span>' + esc(st) + '</span></span><span class="rb-src">' + esc(rv) + '</span></div>'; }
    return pr(42, t.pr1, true, t.pr1s, t.pr1r) + pr(41, t.pr2, false, t.pr2s, t.pr2r) + '<p class="rb-panel-note">' + esc(t.prNote) + '</p>';
  }
  function ctxTabs(L, sel) { var t = T[L]; function tab(i) { return '<span class="rb-tab"' + (i === sel ? ' aria-selected="true"' : '') + '>' + esc(t.tabs[i]) + '</span>'; } return '<div class="rb-tabsbar" style="padding-block-start:18px">' + tab(0) + ph(L, T[L].tagNew, tab(1) + tab(2), { inline: true }) + '</div>'; }

  function thread(L) {
    var s = R.S[L], t = T[L], f = R.FILES[0];
    var log = c.msg(L, 'from', R.MSG[L].studioReq, { time: '09:15' }) + c.msg(L, 'replyLead', R.MSG[L].studio1, { author: 'studio', time: '09:29', files: R.FILES, openFile: 0 });
    var viewer = '<div class="rb-ctx-b">' + c.video(L, f) + ph(L, T[L].tagNew, '<div class="rb-notes"><span class="rb-pin" style="inset-inline-start:30%;inset-block-start:-130px">1</span><p><b>1</b> ' + esc(t.noteTxt) + '</p>' + c.btn(t.send, { icon: 'send', flip: true }) + '</div>') + '</div>';
    return R.screen(L, 1440, 900, P.top(L).replace('<span class="rb-avatar">', c.btn(t.help, { icon: 'help', iconOnly: true, quiet: true }) + '<span class="rb-avatar">') +
      '<div class="rb-cols" style="grid-template-columns:330px minmax(0,1fr) 420px">' + rail(L, 'studio') +
      '<main class="rb-pane">' + thead(L, 'studio') + c.record(L, false) + '<div class="rb-record" style="background:var(--surface);padding-block:14px 8px">' + ph(L, T[L].tagUsage, meter(L, 61, '122k', '200k'), { inline: true }) + '</div>' + '<div class="rb-log">' + log + '</div>' + composer(L, { name: 'studio' }) + '</main>' +
      '<aside class="rb-pane">' + ctxTabs(L, 1) + '<div class="rb-ctx-b" style="padding-block-start:12px">' + ph(L, T[L].tagNew, prs(L)) + '</div><div class="rb-ctx-h">' + icon('video', 'rb-i--sm') + ltr(f.name) + '</div>' + viewer + '</aside></div>');
  }

  function tile(L, id, o) {
    o = o || {}; var a = R.ag(id, L), s = R.S[L], t = T[L];
    var body = o.rate ? '<span class="rb-state is-waiting">' + glyph('stale') + '<span>' + esc(t.rate) + ' · ' + esc(t.resets) + '</span></span><span class="rb-src">' + esc(t.rateSrc) + '</span><div>' + c.btn(t.retry, { icon: 'retry' }) + '</div><p class="rb-panel-note">' + esc(t.retryNote(a.name)) + '</p>'
      : '<span>' + c.state(L, a.state) + '</span>' + (a.live ? c.live(L, a) : '<p class="rb-tile-last">' + R.inline(a.sum) + '</p>') + ph(L, t.tagUsage, meter(L, { api: 38, web: 22, studio: 74, infra: 12, docs: 0 }[id] || 30, { api: '76k', web: '44k', studio: '148k', infra: '24k', docs: '0' }[id] || '60k', '200k'), { inline: true }) + '<span class="rb-src">' + ltr(a.src) + ' · ' + esc(a.ago) + '</span>';
    var inner = '<article class="rb-tile' + (o.sel ? ' is-sel' : '') + (a.state === 'waiting' ? ' rb-tile--waiting' : '') + '" style="border-block-start:4px solid var(--id-' + id + ')">' +
      '<div class="rb-tile-h">' + '<input type="checkbox" class="rb-check"' + (o.checked ? ' checked' : '') + ' aria-label="' + esc(t.select) + ' ' + esc(a.name) + '">' + glyph(a.state) + '<b>' + ltr(a.name) + '</b>' + kbd(id) + '</div>' +
      '<span class="rb-tile-role"><span>' + esc(a.role) + '</span>·' + ltr(a.model + ' · ' + EFF[id]) + '</span>' + body +
      '<div class="rb-tile-acts">' + c.btn(s.openThread, { icon: 'room' }) + c.session(L, { iconOnly: true }) + '</div></article>';
    return o.rate ? ph(L, '005', inner) : inner;
  }
  function deck(L) {
    var s = R.S[L], t = T[L];
    var lead = '<main class="rb-pane">' + thead(L, 'lead') + c.record(L, true) + '<div class="rb-log">' + c.msg(L, 'mine', R.MSG[L].you1, { time: '09:12' }) + c.msg(L, 'replyYou', R.MSG[L].lead2, { time: '09:31', files: [R.FILES[0]] }) + '</div>' + composer(L, { room: true, compact: true }) + '</main>';
    var bar = ph(L, '003', '<div class="rb-selbar">' + icon('check', 'rb-i--sm') + '<b>' + esc(t.selected) + '</b>' + c.btn(t.cancel, { quiet: true }) + c.btn(t.start3, { primary: true, icon: 'play' }) + '</div>');
    var grid = '<section class="rb-pane rb-pane--bg"><div class="rb-band"><div class="rb-band-h">' + glyph('waiting') + esc(s.needsYou) + '<span class="rb-count">2</span></div><div style="display:grid;grid-template-columns:1.4fr 1fr;gap:10px;align-items:start">' + c.perm(L, { compact: true }) + '<div class="rb-tile" style="padding:10px">' + P.needsRows(L) + '</div></div></div>' +
      '<div class="rb-sec" style="padding-inline:16px">' + icon('team', 'rb-i--sm') + esc(s.teamCount) + '<span style="margin-inline-start:auto">' + ph(L, '003', c.btn(t.select, { icon: 'check' }), { inline: true }) + '</span></div><div style="padding:0 14px">' + bar + '</div>' +
      '<div class="rb-deck" style="grid-template-columns:repeat(3,minmax(0,1fr))">' + tile(L, 'api', { sel: true }) + tile(L, 'web') + tile(L, 'studio') + tile(L, 'app', { rate: true, checked: true }) + tile(L, 'infra', { checked: true }) + tile(L, 'docs', { checked: true }) + '</div></section>';
    return R.screen(L, 1440, 1000, P.top(L) + '<div class="rb-cols" style="grid-template-columns:460px minmax(0,1fr)">' + lead + grid + '</div>');
  }

  function phones(L) {
    var s = R.S[L], t = T[L];
    var strip = '<div class="rb-watch" style="padding:6px 10px">' + ['api', 'web', 'studio', 'app'].map(function (id) { var a = R.ag(id, L); return '<span class="rb-wchip">' + idDot(id) + glyph(a.state) + '<b>' + ltr(id) + '</b></span>'; }).join('') + '</div>';
    var lead = P.pbar(L, { back: true, title: esc(s.lead), state: 'ready', right: c.session(L, { iconOnly: true, touch: true }) + c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true, touch: true }) }) + strip +
      '<div class="rb-pbody"><div class="rb-log">' + c.msg(L, 'replyYou', R.MSG[L].lead2, { time: '09:31', files: [R.FILES[0]] }) + '</div>' + composer(L, { room: true, compact: true }) + '</div>';
    var a = R.ag('app', L);
    var rate = P.pbar(L, { back: true, title: idDot('app') + ltr('app'), state: 'idle', sub: esc(t.rateSrc) + ' · ' + esc(R.ag('app', L).ago), right: c.session(L, { iconOnly: true, touch: true }) }) +
      '<div class="rb-pbody"><div class="rb-log">' + c.msg(L, 'mine', L === 'en' ? 'Update the 2.4 release notes in the app.' : 'حدّث ملاحظات إصدار 2.4 في التطبيق.', { time: '13:58' }) +
      ph(L, '005', '<div class="rb-perm" style="border-color:var(--attention)"><div class="rb-perm-h">' + glyph('stale') + '<span>' + esc(t.rate) + ' · ' + esc(t.resets) + '</span></div><p class="rb-perm-why">' + esc(t.retryNote(a.name)) + '</p><div class="rb-perm-acts">' + c.btn(t.retry, { primary: true, icon: 'retry', touch: true }) + c.btn(s.answerTerm.replace(L === 'en' ? 'Answer in' : 'أجب في', L === 'en' ? 'Open' : 'افتح'), { quiet: true, icon: 'terminal', touch: true }) + '</div></div>') + '</div></div>';
    var ask = P.pbar(L, { title: R.ltr('harbour') }) + '<div class="rb-pbody"><div class="rb-scrim"></div></div><div class="rb-sheet" style="block-size:86%"><div class="rb-grab"></div>' +
      ph(L, T[L].tagNew, '<div class="rb-pbar" style="border:0"><span style="padding-inline:8px;display:flex">' + icon('help') + '</span><div class="rb-pbar-t"><b>' + esc(t.ask) + '</b><span class="rb-src">' + esc(t.askSub) + '</span></div></div><div class="rb-log">' + c.msg(L, 'mine', t.askQ, { time: '10:02' }).replace('→ ' + esc(s.lead), '→ ' + esc(t.ask)) + c.msg(L, 'replyYou', t.askA, { author: 'rubban', time: '10:02' }) + '</div>', { style: 'flex:1;display:flex;flex-direction:column' }) + '</div>';
    var canvas = P.pbar(L, { back: true, title: ltr(R.FILES[0].name) }) + '<div class="rb-pbody"><div class="rb-ctx-b" style="padding-block-start:14px">' + c.video(L, R.FILES[0]) +
      ph(L, T[L].tagNew, '<div class="rb-notes"><span class="rb-pin" style="inset-inline-start:68%;inset-block-start:-120px">1</span><p><b>1</b> ' + esc(t.noteTxt) + '</p><div class="rb-composer-in" style="border:1px dashed var(--control-line);border-radius:6px;padding:8px">' + esc(t.notes) + '</div>' + c.btn(t.send, { primary: true, icon: 'send', flip: true, touch: true, block: true }) + '</div>') + '</div></div>';
    return P.phones(L, [[s.lead, lead], [t.rate, rate], [t.ask, ask], [t.notes, canvas]]);
  }

  function legend(L, html) { return html.replace('<div class="rb-stage-h">', '<div class="rb-stage-h"><span class="rb-ph-legend">' + esc(T[L].legend) + '</span>'); }
  R.sampleParts = { T: T, ph: ph, row: row, rail: rail, thead: thead, composer: composer, idDot: idDot, meter: meter, kbd: kbd, EFF: EFF };
  R.sample = {
    thread: function (L) { return legend(L, R.stage('Sample · thread view · 1440', 'studio’s reply, saved prompts, attached image, context meter, PRs & CI, notes on a file, rate limit, Ask Rubban', thread(L))); },
    deck: function (L) { return legend(L, R.stage('Sample · project deck · 1440', 'agent colours, effort, context per agent, ⌘1–6, select several to start, rate-limited tile with Retry', deck(L))); },
    phones: function (L) { return legend(L, R.stage(L === 'en' ? 'Sample · phone 390' : 'Sample · phone 390 · العربية', 'saved prompts + attach, rate limit + Retry, Ask Rubban, notes on a file', phones(L))); }
  };
})();

/* Workbench and Usage (005 US7, 006, 007, 008 US5, 009): tabs, toolbar, status bar, footer,
   icon navigation, the rub console button and the usage dashboard. Placeholders, invented data. */
(function () {
  'use strict';
  var R = window.Rubban, c = R.c, esc = R.esc, ltr = R.ltr, glyph = R.glyph, icon = R.icon, P = R.parts, SP = R.sampleParts, ph = SP.ph;
  R.IC.home = '<path d="M4 11l8-6.5 8 6.5V20h-5.5v-5.5h-5V20H4z"/>';
  R.IC.pulse = '<path d="M3 12h4l2.5-6 4 12 2.5-6H21"/>';
  R.IC.coin = '<circle cx="12" cy="12" r="8.5"/><path d="M14.8 9.2c-.5-.9-1.6-1.4-2.8-1.4-1.6 0-2.8.9-2.8 2.1 0 2.9 5.8 1.4 5.8 4.2 0 1.2-1.3 2.1-3 2.1-1.3 0-2.4-.6-2.9-1.5M12 6.2v1.6M12 16.8v1.4"/>';
  R.IC.grid = '<rect x="4" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5"/>';
  R.IC.gear = '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8"/>';
  R.IC.lock = '<rect x="5.5" y="10.5" width="13" height="9.5" rx="2"/><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>';
  R.IC.globe = '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.5 2.6 2.5 14.4 0 17M12 3.5c-2.5 2.6-2.5 14.4 0 17"/>';
  R.IC.shell = '<path d="M4 6.5l5 5.5-5 5.5M11 18h9"/>';
  R.IC.compress = '<path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/>';
  R.IC.files = '<path d="M7 3.5h7l4 4V20.5H7z"/><path d="M14 3.5v4h4"/>';

  var T = {
    en: {
      nav: ['Home', 'Activity', 'Usage', 'Projects', 'Help', 'Settings', 'Users'],
      tools: ['Attach', 'Terminal', 'Record', 'Files', 'PRs & CI', 'Memory', 'Partner', 'Browser', 'Lock'],
      compact: 'Compact', restart: 'Restart', est: 'est.', weekly: 'Weekly', h5: '5 h', resets: 'resets',
      age: '1 h 12 min', unknownWhy: 'Claude Code doesn’t report this yet',
      footer: 'Rubban 0.3.0', cc: 'Claude Code 2.1.304 · meets 2.1.303', connected: 'Board connected', console: 'rub console',
      filesH: 'Files · studio', vOf: function (a, b) { return 'v' + a + ' of ' + b; }, missing: 'missing', approve: 'Approved', changes: 'Needs changes',
      noteTxt: 'Logo too small here', send: 'Send 1 note to studio', newTab: 'New tab',
      usage: 'Usage', est2: 'Estimate at list prices · price table dated 2026-10-01',
      f: ['Space', 'Project', 'Member', 'Model', 'Range'], all: 'All', d7: '7 days', d30: '30 days', search: 'Search members, models',
      c1: 'Cost to date', c1s: '42 conversations', c2: 'Last 7 days', c2s: '+42% vs the 7 before', c3: 'Cache efficiency', c3s: 'of input from cache',
      overTime: 'Cost per day', byModel: 'By model', split: 'Token split', sIn: 'Input', sOut: 'Output', sCr: 'Cache read', sCw: 'Cache write',
      byMember: 'By member', convs: 'Conversations', cols: ['Member', 'Title', 'Model', 'Cost', 'In', 'Out', 'Cache', 'Turns', 'Date'],
      missingData: '3 conversations without usage data: their Claude Code version did not report it.', asTable: 'Show as table',
      conv: function (n) { return n + ' conversations'; }, more: 'More', toolsH: 'Tools · studio',
      titles: ['Promo video cut', 'Version string check', 'Release screenshots', 'Release notes 2.4', 'Docs search fix']
    },
    ar: {
      nav: ['الرئيسية', 'النشاط', 'الاستخدام', 'المشاريع', 'المساعدة', 'الإعدادات', 'المستخدمون'],
      tools: ['أرفق', 'الطرفية', 'السجلّ', 'الملفات', 'طلبات الدمج', 'الذاكرة', 'طرفية جانبية', 'المتصفح', 'قفل'],
      compact: 'ضغط السياق', restart: 'أعد التشغيل', est: 'تقديرًا', weekly: 'أسبوعي', h5: '5 ساعات', resets: 'يُستأنف',
      age: 'ساعة و12 دقيقة', unknownWhy: 'لا يبلّغ Claude Code عن هذا بعد',
      footer: 'ربّان 0.3.0', cc: 'Claude Code 2.1.304 · يستوفي 2.1.303', connected: 'اللوحة متصلة', console: 'طرفية rub',
      filesH: 'الملفات · studio', vOf: function (a, b) { return 'الإصدار ' + a + ' من ' + b; }, missing: 'مفقود', approve: 'مقبول', changes: 'يحتاج تعديلات',
      noteTxt: 'الشعار صغير هنا', send: 'أرسل ملاحظة واحدة إلى studio', newTab: 'تبويب جديد',
      usage: 'الاستخدام', est2: 'تقدير بأسعار القائمة · جدول أسعار بتاريخ 2026-10-01',
      f: ['المساحة', 'المشروع', 'العضو', 'النموذج', 'المدى'], all: 'الكل', d7: '7 أيام', d30: '30 يومًا', search: 'ابحث في الأعضاء والنماذج',
      c1: 'التكلفة حتى الآن', c1s: '42 محادثة', c2: 'آخر 7 أيام', c2s: '‎+42% مقارنة بالسبعة السابقة', c3: 'كفاءة التخزين المؤقت', c3s: 'من المدخلات من الذاكرة المؤقتة',
      overTime: 'التكلفة اليومية', byModel: 'حسب النموذج', split: 'توزيع الرموز', sIn: 'مدخلات', sOut: 'مخرجات', sCr: 'قراءة مؤقتة', sCw: 'كتابة مؤقتة',
      byMember: 'حسب العضو', convs: 'المحادثات', cols: ['العضو', 'العنوان', 'النموذج', 'التكلفة', 'مدخلات', 'مخرجات', 'مؤقت', 'الجولات', 'التاريخ'],
      missingData: '3 محادثات بلا بيانات استخدام: لم يبلّغ عنها إصدار Claude Code الذي عملت عليه.', asTable: 'اعرضها جدولًا',
      conv: function (n) { return n + ' محادثة'; }, more: 'المزيد', toolsH: 'الأدوات · studio',
      titles: ['مونتاج الفيديو الترويجي', 'فحص رقم الإصدار', 'لقطات الإصدار', 'ملاحظات إصدار 2.4', 'إصلاح البحث في التوثيق']
    }
  };
  var NAVI = ['home', 'pulse', 'coin', 'grid', 'help', 'gear', 'team'];
  var TOOLI = ['image', 'terminal', 'history', 'files', 'pr', 'book', 'shell', 'globe', 'lock'];
  var TOOLTAG = ['006', '', '', '007', '007', '007', '007', '007', '006'];

  function iconNav(L, sel, o) {
    o = o || {}; var t = T[L];
    return '<nav class="rb-inav" aria-label="Rubban">' + t.nav.map(function (n, i) {
      var item = '<span class="rb-inav-i"' + (i === sel ? ' aria-current="page"' : '') + '>' + icon(NAVI[i]) + '<span>' + esc(n) + '</span></span>';
      return i === 2 ? ph(L, '008', item, { inline: true }) : item;
    }).join('') + '</nav>';
  }
  function tabs(L, cur) {
    var t = T[L], s = R.S[L];
    return ph(L, '005', '<div class="rb-tabstrip" role="tablist">' + ['lead', 'api', 'studio', 'web'].map(function (id) {
      var a = R.ag(id, L);
      return '<span class="rb-stab" role="tab"' + (id === cur ? ' aria-selected="true"' : '') + '>' + SP.idDot(id) + glyph(a.state) + '<b>' + (id === 'lead' ? esc(a.name) : ltr(a.name)) + '</b>' + (id === 'web' ? '<span class="rb-count" style="block-size:16px;min-inline-size:16px;font-size:10px">1</span>' : '') + '<span class="rb-stab-x">' + icon('close', 'rb-i--sm') + '</span></span>';
    }).join('') + '<span class="rb-stab rb-stab--new" aria-label="' + esc(t.newTab) + '">' + icon('plus', 'rb-i--sm') + '</span></div>', { style: 'margin:0;border-radius:0;outline-offset:-2px', inside: true });
  }
  function toolbar(L, sel, o) {
    o = o || {}; var t = T[L];
    return ph(L, '006 · 007', '<div class="rb-toolbar">' + t.tools.map(function (n, i) {
      var lab = o.compact && i !== sel ? '<span class="rb-vh">' + esc(n) + '</span>' : '<span>' + esc(n) + '</span>';
      return '<button class="rb-tool' + (o.compact && i !== sel ? ' rb-tool--icon' : '') + '" title="' + esc(n) + '"' + (i === sel ? ' aria-pressed="true"' : '') + '>' + icon(TOOLI[i], 'rb-i--sm') + lab + '</button>';
    }).join('') + '</div>', { style: 'margin:0;border-radius:0;outline-offset:-2px', inside: true });
  }
  function statusbar(L, o) {
    o = o || {}; var t = T[L];
    function it(x, cls) { return '<span class="rb-sb-i' + (cls ? ' ' + cls : '') + '">' + x + '</span>'; }
    return ph(L, '008 · 006', '<div class="rb-statusbar">' +
      it(SP.idDot('studio') + ltr('opus · high')) +
      (it(SP.meter(L, 61, '122k', '200k')) + it(ltr('≈ $3.12') + ' <span class="rb-soft">' + esc(t.est) + '</span>') + it('<bdi dir="ltr"><span class="is-ready">+412</span> <span class="is-error">−96</span></bdi>') +
        it(esc(t.h5) + ' <span class="rb-mini" style="--p:41%"></span> ' + ltr('41%') + ' <span class="rb-soft">' + esc(t.resets) + ' ' + ltr('18:47') + '</span>') +
        it(esc(t.weekly) + ' <b title="' + esc(t.unknownWhy) + '">—</b>')) +
      it(icon('history', 'rb-i--sm') + esc(t.age), 'rb-soft') +
      '<span class="rb-sb-acts">' + c.btn(t.compact, { quiet: true, icon: 'compress' }) + c.btn(t.restart, { quiet: true, icon: 'retry' }) + '</span></div>', { style: 'margin:0;border-radius:0;outline-offset:-2px', inside: true });
  }
  function footer(L) {
    var t = T[L];
    return '<footer class="rb-footer">' + '<span class="rb-state is-ready">' + glyph('ready') + esc(t.connected) + '</span><span>' + esc(t.footer) + '</span><span>' + ltr(t.cc) + '</span>' +
      '<span style="margin-inline-start:auto">' + ph(L, '009', c.btn(t.console, { icon: 'shell' }), { inline: true }) + '</span></footer>';
  }
  function filesPane(L) {
    var t = T[L], f = R.FILES;
    function fv(file, v, n, extra) { return '<div class="rb-fv">' + '<span class="rb-chip-ic">' + icon('video', 'rb-i--sm') + '</span><span style="display:grid;min-inline-size:0"><b class="rb-chip-n">' + ltr(file.name) + '</b><span class="rb-chip-m">' + esc(t.vOf(v, n)) + ' · ' + ltr(file.meta) + '</span></span>' + (extra || '') + '</div>'; }
    return '<div class="rb-ctx-h">' + icon('files', 'rb-i--sm') + esc(t.filesH) + '</div><div class="rb-ctx-b">' +
      ph(L, '007', fv(f[0], 2, 2, '<span class="rb-state is-ready" style="margin-inline-start:auto">' + icon('check', 'rb-i--sm') + esc(t.approve) + '</span>') + fv(f[1], 1, 1) +
        '<div class="rb-fv" style="opacity:.75"><span class="rb-chip-ic">' + icon('video', 'rb-i--sm') + '</span><span style="display:grid"><b class="rb-chip-n">' + ltr('promo-v2.3.mp4') + '</b><span class="rb-chip-m">' + esc(t.vOf(1, 2)) + ' · ' + esc(t.missing) + '</span></span></div>') +
      c.video(L, f[0]) +
      ph(L, '007', '<div class="rb-notes"><span class="rb-pin" style="inset-inline-start:30%;inset-block-start:-120px">1</span><p><b>1</b> ' + esc(t.noteTxt) + '</p><div class="rb-tile-acts">' + c.btn(t.send, { icon: 'send', flip: true, primary: true }) + c.btn(t.changes, {}) + '</div></div>') + '</div>';
  }
  function workbench(L) {
    var s = R.S[L];
    var log = c.msg(L, 'from', R.MSG[L].studioReq, { time: '09:15' }) + c.msg(L, 'replyLead', R.MSG[L].studio1, { author: 'studio', time: '09:29', files: R.FILES, openFile: 0 });
    var main = '<main class="rb-pane">' + tabs(L, 'studio') + SP.thead(L, 'studio') + c.record(L, false) + '<div class="rb-log">' + log + '</div>' + SP.composer(L, { name: 'studio' }) + toolbar(L, 3, { compact: true }) + statusbar(L) + '</main>';
    return R.screen(L, 1440, 940, P.top(L) + '<div class="rb-cols" style="grid-template-columns:76px 300px minmax(0,1fr) 400px">' + iconNav(L, -1) + SP.rail(L, 'studio') + main + '<aside class="rb-pane">' + filesPane(L) + '</aside></div>' + footer(L));
  }

  // ---- Usage dashboard (008 US5)
  var DAYS = ['10-07', '10-08', '10-09', '10-10', '10-11', '10-12', '10-13', '10-14', '10-15', '10-16', '10-17', '10-18', '10-19', '10-20'];
  var COST = [1.2, 0.8, 2.6, 1.9, 0.4, 0.6, 2.1, 3.4, 1.7, 2.9, 1.1, 0.9, 2.4, 5.6];
  function chart(L) {
    var w = 620, h = 180, max = 6, n = COST.length, pts = COST.map(function (v, i) { return [Math.round(30 + i * (w - 40) / (n - 1)), Math.round(h - 24 - v / max * (h - 44))]; });
    var line = pts.map(function (p) { return p.join(','); }).join(' ');
    var area = '30,' + (h - 24) + ' ' + line + ' ' + pts[n - 1][0] + ',' + (h - 24);
    var grid = [0, 2, 4, 6].map(function (v) { var y = Math.round(h - 24 - v / max * (h - 44)); return '<line x1="30" x2="' + (w - 10) + '" y1="' + y + '" y2="' + y + '" class="rb-ch-grid"/><text x="0" y="' + (y + 4) + '" class="rb-ch-t">$' + v + '</text>'; }).join('');
    var lbl = pts.filter(function (_, i) { return i % 3 === 0 || i === n - 1; }).map(function (p, k) { var i = pts.indexOf(p); return '<text x="' + (p[0] - 14) + '" y="' + (h - 4) + '" class="rb-ch-t">' + DAYS[i] + '</text>'; }).join('');
    return '<svg class="rb-chart" viewBox="0 0 ' + w + ' ' + h + '" dir="ltr" role="img" aria-label="' + esc(T[L].overTime) + '">' + grid + '<polygon points="' + area + '" class="rb-ch-area"/><polyline points="' + line + '" class="rb-ch-line"/>' + pts.map(function (p) { return '<circle cx="' + p[0] + '" cy="' + p[1] + '" r="3" class="rb-ch-dot"/>'; }).join('') + lbl + '</svg>';
  }
  function bars(rows, o) {
    o = o || {}; var max = Math.max.apply(null, rows.map(function (r) { return r[1]; }));
    return '<div class="rb-bars">' + rows.map(function (r) { return '<div class="rb-bar"><span class="rb-bar-l">' + (o.id ? SP.idDot(r[0]) : '') + (o.raw ? r[0] : ltr(r[0])) + '</span><span class="rb-bar-v">' + ltr(r[2]) + '</span><span class="rb-bar-t"><i style="inline-size:' + Math.round(r[1] / max * 100) + '%"></i></span></div>'; }).join('') + '</div>';
  }
  function usageBody(L, phone) {
    var t = T[L];
    var cards = '<div class="rb-cards">' +
      '<div class="rb-card"><span class="rb-card-k">' + esc(t.c1) + '</span><b class="rb-card-v">' + ltr('≈ $48.20') + '</b><span class="rb-src">' + esc(t.c1s) + '</span></div>' +
      '<div class="rb-card"><span class="rb-card-k">' + esc(t.c2) + '</span><b class="rb-card-v">' + ltr('≈ $14.86') + '</b><span class="rb-src">' + esc(t.c2s) + '</span></div>' +
      '<div class="rb-card"><span class="rb-card-k">' + esc(t.c3) + '</span><b class="rb-card-v">' + ltr('91%') + '</b><span class="rb-src">' + esc(t.c3s) + '</span></div></div>';
    var members = [['studio', 19.4, '$19.40 · ' + t.conv(9)], ['api', 11.2, '$11.20 · ' + t.conv(12)], ['web', 8.9, '$8.90 · ' + t.conv(7)], ['lead', 5.1, '$5.10 · ' + t.conv(8)], ['app', 2.6, '$2.60 · ' + t.conv(4)], ['docs', 1.0, '$1.00 · ' + t.conv(2)]];
    var models = [['opus', 27.1, '$27.10 · 56%'], ['sonnet', 19.0, '$19.00 · 39%'], ['haiku', 2.1, '$2.10 · 5%']];
    var split = '<dl class="rb-dl"><dt>' + esc(t.sIn) + '</dt><dd>' + ltr('$9.80 · 1.9M') + '</dd><dt>' + esc(t.sOut) + '</dt><dd>' + ltr('$21.40 · 0.6M') + '</dd><dt>' + esc(t.sCr) + '</dt><dd>' + ltr('$11.30 · 37.6M') + '</dd><dt>' + esc(t.sCw) + '</dt><dd>' + ltr('$5.70 · 1.5M') + '</dd></dl>';
    var miss = '<div class="rb-miss">' + glyph('stale') + '<span>' + esc(t.missingData) + '</span></div>';
    if (phone) return cards + miss + '<section class="rb-box"><h3>' + esc(t.byMember) + '</h3>' + bars(members.slice(0, 5), { id: true }) + '</section><section class="rb-box"><h3>' + esc(t.byModel) + '</h3>' + bars(models) + '</section>';
    var rows = [['studio', 0, 'opus', '$6.12', '412k', '88k', '9.8M', '14', '10-20'], ['api', 1, 'sonnet', '$2.40', '301k', '41k', '6.1M', '9', '10-20'], ['web', 2, 'sonnet', '$1.95', '188k', '30k', '4.4M', '6', '10-20'], ['app', 3, 'sonnet', '$1.10', '96k', '22k', '2.0M', '5', '10-19'], ['docs', 4, 'haiku', '$0.21', '61k', '9k', '0.8M', '3', '10-18']];
    var table = '<table class="rb-table"><thead><tr>' + t.cols.map(function (h) { return '<th>' + esc(h) + '</th>'; }).join('') + '</tr></thead><tbody>' + rows.map(function (r) { return '<tr><td>' + SP.idDot(r[0]) + ' ' + ltr(r[0]) + '</td><td>' + esc(t.titles[r[1]]) + '</td>' + r.slice(2).map(function (v) { return '<td>' + ltr(v) + '</td>'; }).join('') + '</tr>'; }).join('') + '</tbody></table>';
    return cards + '<div class="rb-ugrid"><section class="rb-box"><h3>' + esc(t.overTime) + '<button class="rb-btn rb-btn--quiet" style="margin-inline-start:auto;min-block-size:26px">' + esc(t.asTable) + '</button></h3>' + chart(L) + '</section><section class="rb-box"><h3>' + esc(t.byModel) + '</h3>' + bars(models) + '<h3 style="margin-block-start:14px">' + esc(t.split) + '</h3>' + split + '</section></div>' +
      '<div class="rb-ugrid"><section class="rb-box"><h3>' + esc(t.byMember) + '</h3>' + bars(members, { id: true }) + '</section><section class="rb-box"><h3>' + esc(t.convs) + '</h3>' + table + miss + '</section></div>';
  }
  function filters(L) {
    var t = T[L];
    return '<div class="rb-ufilters">' + t.f.slice(0, 4).map(function (f) { return '<span class="rb-select"><span class="rb-soft">' + esc(f) + '</span> ' + esc(t.all) + icon('down', 'rb-i--sm') + '</span>'; }).join('') +
      '<span class="rb-seg"><span class="rb-soft">' + esc(t.f[4]) + '</span><span>' + esc(t.d7) + '</span><span aria-pressed="true">' + esc(t.d30) + '</span><span>' + esc(t.all) + '</span></span><span class="rb-searchbox" style="inline-size:240px;margin:0">' + icon('search', 'rb-i--sm') + '<span>' + esc(t.search) + '</span></span></div>';
  }
  function usage(L) {
    var t = T[L];
    var main = '<main class="rb-pane rb-pane--bg" style="overflow:hidden"><div class="rb-uhead"><h2>' + icon('coin') + esc(t.usage) + '</h2><span class="rb-src">' + esc(t.est2) + '</span></div>' + filters(L) + '<div class="rb-ubody">' + usageBody(L) + '</div></main>';
    return R.screen(L, 1440, 1060, P.top(L) + '<div class="rb-cols" style="grid-template-columns:76px minmax(0,1fr)">' + iconNav(L, 2) + ph(L, '008', main, { style: 'margin:0;display:flex;min-block-size:0' }) + '</div>' + footer(L));
  }
  function phones(L) {
    var s = R.S[L], t = T[L];
    var sbPhone = '<div class="rb-statusbar rb-statusbar--phone">' + ph(L, '008', '<span class="rb-sb-i">' + SP.meter(L, 61, '122k', '200k') + '</span><span class="rb-sb-i">' + ltr('≈ $3.12') + '</span><span class="rb-sb-i"><bdi dir="ltr"><span class="is-ready">+412</span> <span class="is-error">−96</span></bdi></span>', { inline: true }) + '</div>';
    var thread = P.pbar(L, { back: true, title: SP.idDot('studio') + ltr('studio'), state: 'ready', right: c.session(L, { iconOnly: true, touch: true }) + c.btn(s.more, { icon: 'more', iconOnly: true, quiet: true, touch: true }) }) + sbPhone +
      '<div class="rb-pbody"><div class="rb-log">' + c.msg(L, 'replyLead', R.MSG[L].studio1, { author: 'studio', time: '09:29', files: [R.FILES[0]] }) + '</div>' + SP.composer(L, { name: 'studio', compact: true }) + '</div>';
    var tools = P.pbar(L, { back: true, title: SP.idDot('studio') + ltr('studio'), state: 'ready' }) + '<div class="rb-pbody"><div class="rb-scrim"></div></div><div class="rb-sheet" style="block-size:72%"><div class="rb-grab"></div><div class="rb-ctx-h">' + esc(t.toolsH) + '</div>' +
      '<div class="rb-toolgrid">' + t.tools.map(function (n, i) { var b = '<button class="rb-tool rb-tool--big">' + icon(TOOLI[i]) + '<span>' + esc(n) + '</span></button>'; return TOOLTAG[i] ? ph(L, TOOLTAG[i], b, { style: 'margin:0' }) : b; }).join('') + '</div>' +
      '<div style="padding:0 16px 16px;display:flex;gap:8px">' + ph(L, '006', c.btn(t.compact, { icon: 'compress', touch: true }) + ' ' + c.btn(t.restart, { icon: 'retry', touch: true }), { inline: true }) + '</div></div>';
    var use = P.pbar(L, { title: icon('coin') + esc(t.usage) }) + '<div class="rb-pbody"><div class="rb-ubody" style="padding:12px">' + ph(L, '008', '<span class="rb-src" style="display:block;padding:4px">' + esc(t.est2) + '</span><div class="rb-seg" style="margin:4px"><span>' + esc(t.d7) + '</span><span aria-pressed="true">' + esc(t.d30) + '</span><span>' + esc(t.all) + '</span></div>' + usageBody(L, true)) + '</div></div>' + P.ptabs(L, -1, [s.needsYou, s.team, s.lead, t.more]);
    var more = P.pbar(L, { title: esc(t.more) }) + '<div class="rb-pbody"><div class="rb-pane-b" style="padding:8px">' + t.nav.map(function (n, i) { var r = '<span class="rb-link rb-link--big">' + icon(NAVI[i]) + esc(n) + icon('fwd', 'rb-i--sm', true) + '</span>'; return i === 2 ? ph(L, '008', r) : r; }).join('') +
      ph(L, '009', '<span class="rb-link rb-link--big">' + icon('shell') + esc(t.console) + icon('fwd', 'rb-i--sm', true) + '</span>') + '</div><div class="rb-footer" style="flex-direction:column;align-items:flex-start;margin-block-start:auto"><span class="rb-state is-ready">' + glyph('ready') + esc(t.connected) + '</span><span>' + esc(t.footer) + ' · ' + ltr(t.cc) + '</span></div></div>' + P.ptabs(L, 3, [s.needsYou, s.team, s.lead, t.more]);
    return P.phones(L, [[R.S[L].lead === 'Lead' ? 'Thread + status' : 'المحادثة والحالة', thread], [t.toolsH, tools], [t.usage, use], [t.more, more]]);
  }
  function legend(L, html) { return html.replace('<div class="rb-stage-h">', '<div class="rb-stage-h"><span class="rb-ph-legend">' + esc(SP.T[L].legend) + '</span>'); }
  R.work = {
    desktop: function (L) { return legend(L, R.stage('Workbench · 1440', 'tabs, toolbar, status bar, footer, icon navigation, Files and notes, rub console', workbench(L))); },
    usage: function (L) { return legend(L, R.stage('Usage · 1440', 'estimate at list prices; space, project, member, model and range filters; missing data said, never zero', usage(L))); },
    phones: function (L) { return legend(L, R.stage(L === 'en' ? 'Workbench and Usage · phone 390' : 'Workbench and Usage · phone 390 · العربية', 'status strip, tools sheet, usage, More', phones(L))); }
  };
})();
