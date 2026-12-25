(() => {
  'use strict';

  const STORAGE_KEY = 'roshi_face_id_site_locale';
  const SUPPORTED = ['en', 'es', 'zh', 'hi', 'ar', 'pt', 'fr', 'ja', 'de', 'ko'];
  const LOCALE_LABELS = {
    en: 'English',
    es: 'Español',
    zh: '中文',
    hi: 'हिन्दी',
    ar: 'العربية',
    pt: 'Português',
    fr: 'Français',
    ja: '日本語',
    de: 'Deutsch',
    ko: '한국어',
  };

  const DICT = {
    en: {
      'skip': 'Skip to main content',
      'nav.aria': 'Primary navigation',
      'nav.brand': "Roshi's Face ID MCP",
      'nav.menu': 'Menu',
      'nav.overview': 'Overview',
      'nav.arch': 'Architecture',
      'nav.tools': 'Tools & API',
      'nav.privacy': 'Privacy & Consent',
      'nav.github': 'GitHub Repo ↗',
      'nav.lang_label': 'Language',
      'footer.mit': "Roshi's Face ID MCP · MIT License ·",
      'footer.local': "Roshi's Face ID MCP · 100% Local ·",
      'idx.h1': 'Enroll Once. Recognize Multiple People Across Every Local App.',
      'idx.install': 'Quick Install (Any MCP Host)',
      'arch.h1': 'Shared Local Recognition Architecture',
      'arch.h2': 'Canonical Local Ecosystem Ports',
      'tools.h1': 'MCP Tools & Shared REST/SSE Endpoints',
      'tools.h2': 'REST & SSE Endpoints',
      'priv.h1': 'Local Biometric Privacy, Consent & Safety',
      'status.switched': 'Language switched to English.',
    },
    es: {
      'skip': 'Saltar al contenido principal',
      'nav.aria': 'Navegación principal',
      'nav.brand': 'Face ID MCP de Roshi',
      'nav.menu': 'Menú',
      'nav.overview': 'Resumen',
      'nav.arch': 'Arquitectura',
      'nav.tools': 'Herramientas y API',
      'nav.privacy': 'Privacidad y consentimiento',
      'nav.github': 'Repositorio GitHub ↗',
      'nav.lang_label': 'Idioma',
      'footer.mit': 'Face ID MCP de Roshi · Licencia MIT ·',
      'footer.local': 'Face ID MCP de Roshi · 100 % local ·',
      'idx.h1': 'Registra una vez. Reconoce a múltiples personas en cada app local.',
      'idx.install': 'Instalación rápida (cualquier host MCP)',
      'arch.h1': 'Arquitectura de reconocimiento local compartido',
      'arch.h2': 'Puertos canónicos del ecosistema local',
      'tools.h1': 'Herramientas MCP y endpoints REST/SSE compartidos',
      'tools.h2': 'Endpoints REST y SSE',
      'priv.h1': 'Privacidad biométrica local, consentimiento y seguridad',
      'status.switched': 'Idioma cambiado a Español.',
    },
    zh: {
      'skip': '跳到主要内容',
      'nav.aria': '主导航',
      'nav.brand': 'Roshi 人脸识别 MCP',
      'nav.menu': '菜单',
      'nav.overview': '概览',
      'nav.arch': '架构',
      'nav.tools': '工具与 API',
      'nav.privacy': '隐私与授权',
      'nav.github': 'GitHub 仓库 ↗',
      'nav.lang_label': '语言',
      'footer.mit': 'Roshi 人脸识别 MCP · MIT 许可证 ·',
      'footer.local': 'Roshi 人脸识别 MCP · 100% 本地运行 ·',
      'idx.h1': '一次录入，在每个本地应用中同时识别多人。',
      'idx.install': '快速安装（支持任意 MCP 客户端）',
      'arch.h1': '共享本地识别架构',
      'arch.h2': '标准本地生态端口',
      'tools.h1': 'MCP 工具与共享 REST/SSE 接口',
      'tools.h2': 'REST 与 SSE 接口',
      'priv.h1': '本地生物识别隐私、授权与安全',
      'status.switched': '语言已切换为中文。',
    },
    hi: {
      'skip': 'मुख्य सामग्री पर जाएँ',
      'nav.aria': 'मुख्य नेविगेशन',
      'nav.brand': 'रोशी फेस आईडी MCP',
      'nav.menu': 'मेनू',
      'nav.overview': 'अवलोकन',
      'nav.arch': 'आर्किटेक्चर',
      'nav.tools': 'टूल और API',
      'nav.privacy': 'गोपनीयता और सहमति',
      'nav.github': 'GitHub रेपो ↗',
      'nav.lang_label': 'भाषा',
      'footer.mit': 'रोशी फेस आईडी MCP · MIT लाइसेंस ·',
      'footer.local': 'रोशी फेस आईडी MCP · 100% स्थानीय ·',
      'idx.h1': 'एक बार नामांकन करें। हर स्थानीय ऐप में कई लोगों को पहचानें।',
      'idx.install': 'त्वरित इंस्टॉल (कोई भी MCP होस्ट)',
      'arch.h1': 'साझा स्थानीय पहचान आर्किटेक्चर',
      'arch.h2': 'मानक स्थानीय इकोसिस्टम पोर्ट',
      'tools.h1': 'MCP टूल और साझा REST/SSE एंडपॉइंट',
      'tools.h2': 'REST और SSE एंडपॉइंट',
      'priv.h1': 'स्थानीय बायोमेट्रिक गोपनीयता, सहमति और सुरक्षा',
      'status.switched': 'भाषा हिन्दी में बदल दी गई है।',
    },
    ar: {
      'skip': 'الانتقال إلى المحتوى الرئيسي',
      'nav.aria': 'التنقل الرئيسي',
      'nav.brand': 'معرّف الوجه MCP من روشي',
      'nav.menu': 'القائمة',
      'nav.overview': 'نظرة عامة',
      'nav.arch': 'البنية',
      'nav.tools': 'الأدوات وواجهة البرمجة',
      'nav.privacy': 'الخصوصية والموافقة',
      'nav.github': 'مستودع GitHub ↗',
      'nav.lang_label': 'اللغة',
      'footer.mit': 'معرّف الوجه MCP من روشي · رخصة MIT ·',
      'footer.local': 'معرّف الوجه MCP من روشي · محلي 100% ·',
      'idx.h1': 'سجّل مرة واحدة. وتعرّف على عدة أشخاص عبر كل تطبيق محلي.',
      'idx.install': 'التثبيت السريع (لأي مضيف MCP)',
      'arch.h1': 'بنية التعرّف المحلي المشترك',
      'arch.h2': 'منافذ المنظومة المحلية القياسية',
      'tools.h1': 'أدوات MCP ونقاط REST/SSE المشتركة',
      'tools.h2': 'نقاط REST و SSE',
      'priv.h1': 'الخصوصية البيومترية المحلية والموافقة والأمان',
      'status.switched': 'تم تغيير اللغة إلى العربية.',
    },
    pt: {
      'skip': 'Pular para o conteúdo principal',
      'nav.aria': 'Navegação principal',
      'nav.brand': 'Face ID MCP do Roshi',
      'nav.menu': 'Menu',
      'nav.overview': 'Visão geral',
      'nav.arch': 'Arquitetura',
      'nav.tools': 'Ferramentas e API',
      'nav.privacy': 'Privacidade e consentimento',
      'nav.github': 'Repositório GitHub ↗',
      'nav.lang_label': 'Idioma',
      'footer.mit': 'Face ID MCP do Roshi · Licença MIT ·',
      'footer.local': 'Face ID MCP do Roshi · 100% local ·',
      'idx.h1': 'Cadastre uma vez. Reconheça várias pessoas em cada app local.',
      'idx.install': 'Instalação rápida (qualquer host MCP)',
      'arch.h1': 'Arquitetura compartilhada de reconhecimento local',
      'arch.h2': 'Portas canônicas do ecossistema local',
      'tools.h1': 'Ferramentas MCP e endpoints REST/SSE compartilhados',
      'tools.h2': 'Endpoints REST e SSE',
      'priv.h1': 'Privacidade biométrica local, consentimento e segurança',
      'status.switched': 'Idioma alterado para Português.',
    },
    fr: {
      'skip': 'Aller au contenu principal',
      'nav.aria': 'Navigation principale',
      'nav.brand': 'Face ID MCP de Roshi',
      'nav.menu': 'Menu',
      'nav.overview': 'Aperçu',
      'nav.arch': 'Architecture',
      'nav.tools': 'Outils et API',
      'nav.privacy': 'Confidentialité et consentement',
      'nav.github': 'Dépôt GitHub ↗',
      'nav.lang_label': 'Langue',
      'footer.mit': 'Face ID MCP de Roshi · Licence MIT ·',
      'footer.local': 'Face ID MCP de Roshi · 100 % local ·',
      'idx.h1': 'Enregistrez une fois. Reconnaissez plusieurs personnes dans chaque app locale.',
      'idx.install': 'Installation rapide (tout hôte MCP)',
      'arch.h1': 'Architecture de reconnaissance locale partagée',
      'arch.h2': "Ports canoniques de l'écosystème local",
      'tools.h1': 'Outils MCP et points de terminaison REST/SSE partagés',
      'tools.h2': 'Points de terminaison REST et SSE',
      'priv.h1': 'Confidentialité biométrique locale, consentement et sûreté',
      'status.switched': 'Langue passée en Français.',
    },
    ja: {
      'skip': 'メインコンテンツへスキップ',
      'nav.aria': 'メインナビゲーション',
      'nav.brand': 'Roshi Face ID MCP',
      'nav.menu': 'メニュー',
      'nav.overview': '概要',
      'nav.arch': 'アーキテクチャ',
      'nav.tools': 'ツールと API',
      'nav.privacy': 'プライバシーと同意',
      'nav.github': 'GitHub リポジトリ ↗',
      'nav.lang_label': '言語',
      'footer.mit': 'Roshi Face ID MCP · MIT ライセンス ·',
      'footer.local': 'Roshi Face ID MCP · 100% ローカル ·',
      'idx.h1': '一度登録すれば、あらゆるローカルアプリで複数人を認識。',
      'idx.install': 'クイックインストール（全 MCP ホスト対応）',
      'arch.h1': '共有ローカル認識アーキテクチャ',
      'arch.h2': 'ローカルエコシステム標準ポート',
      'tools.h1': 'MCP ツールと共有 REST/SSE エンドポイント',
      'tools.h2': 'REST & SSE エンドポイント',
      'priv.h1': 'ローカル生体認証プライバシー・同意・安全性',
      'status.switched': '言語を日本語に切り替えました。',
    },
    de: {
      'skip': 'Zum Hauptinhalt springen',
      'nav.aria': 'Hauptnavigation',
      'nav.brand': 'Roshis Face ID MCP',
      'nav.menu': 'Menü',
      'nav.overview': 'Überblick',
      'nav.arch': 'Architektur',
      'nav.tools': 'Tools & API',
      'nav.privacy': 'Datenschutz & Einwilligung',
      'nav.github': 'GitHub-Repo ↗',
      'nav.lang_label': 'Sprache',
      'footer.mit': 'Roshis Face ID MCP · MIT-Lizenz ·',
      'footer.local': 'Roshis Face ID MCP · 100 % lokal ·',
      'idx.h1': 'Einmal registrieren. Mehrere Personen in jeder lokalen App erkennen.',
      'idx.install': 'Schnellinstallation (jeder MCP-Host)',
      'arch.h1': 'Gemeinsame lokale Erkennungsarchitektur',
      'arch.h2': 'Kanonische lokale Ökosystem-Ports',
      'tools.h1': 'MCP-Tools & gemeinsame REST/SSE-Endpunkte',
      'tools.h2': 'REST- & SSE-Endpunkte',
      'priv.h1': 'Lokaler biometrischer Datenschutz, Einwilligung & Sicherheit',
      'status.switched': 'Sprache auf Deutsch umgestellt.',
    },
    ko: {
      'skip': '본문으로 건너뛰기',
      'nav.aria': '기본 탐색',
      'nav.brand': 'Roshi Face ID MCP',
      'nav.menu': '메뉴',
      'nav.overview': '개요',
      'nav.arch': '아키텍처',
      'nav.tools': '도구 및 API',
      'nav.privacy': '개인정보 및 동의',
      'nav.github': 'GitHub 저장소 ↗',
      'nav.lang_label': '언어',
      'footer.mit': 'Roshi Face ID MCP · MIT 라이선스 ·',
      'footer.local': 'Roshi Face ID MCP · 100% 로컬 ·',
      'idx.h1': '한 번 등록하면 모든 로컬 앱에서 여러 사람을 인식합니다.',
      'idx.install': '빠른 설치 (모든 MCP 호스트)',
      'arch.h1': '공유 로컬 인식 아키텍처',
      'arch.h2': '표준 로컬 에코시스템 포트',
      'tools.h1': 'MCP 도구 및 공유 REST/SSE 엔드포인트',
      'tools.h2': 'REST 및 SSE 엔드포인트',
      'priv.h1': '로컬 생체인식 개인정보, 동의 및 안전성',
      'status.switched': '언어가 한국어로 전환되었습니다.',
    },
  };

  function normalizeLocaleTag(tag) {
    if (!tag || typeof tag !== 'string') return '';
    const cleaned = tag.trim().replace(/_/g, '-');
    if (!cleaned) return '';
    try {
      if (typeof Intl !== 'undefined' && typeof Intl.Locale === 'function') {
        const loc = new Intl.Locale(cleaned);
        const maxLoc = typeof loc.maximize === 'function' ? loc.maximize() : loc;
        const lang = (maxLoc.language || loc.language || '').toLowerCase();
        if (SUPPORTED.includes(lang)) return lang;
      }
    } catch (_) {}
    const base = cleaned.toLowerCase().split('-')[0];
    return SUPPORTED.includes(base) ? base : '';
  }

  function resolvePreferredLocale() {
    try {
      const qs = new URLSearchParams(window.location.search || '');
      const qLang = normalizeLocaleTag(qs.get('lang') || '');
      if (qLang) {
        try { window.localStorage.setItem(STORAGE_KEY, qLang); } catch (_) {}
        return qLang;
      }
    } catch (_) {}

    try {
      const saved = normalizeLocaleTag(window.localStorage.getItem(STORAGE_KEY) || '');
      if (saved) return saved;
    } catch (_) {}

    const navList = [];
    if (Array.isArray(navigator.languages)) navList.push(...navigator.languages);
    if (navigator.language) navList.push(navigator.language);
    for (const candidate of navList) {
      const matched = normalizeLocaleTag(candidate);
      if (matched) return matched;
    }
    return 'en';
  }

  function applyLocale(locale, opts = {}) {
    const loc = SUPPORTED.includes(locale) ? locale : 'en';
    const messages = DICT[loc] || DICT.en;
    const htmlEl = document.documentElement;
    htmlEl.lang = loc;
    htmlEl.dir = loc === 'ar' ? 'rtl' : 'ltr';

    document.querySelectorAll('[data-i18n]').forEach((el) => {
      const key = el.getAttribute('data-i18n');
      if (key && messages[key]) el.textContent = messages[key];
    });
    document.querySelectorAll('[data-i18n-aria]').forEach((el) => {
      const key = el.getAttribute('data-i18n-aria');
      if (key && messages[key]) el.setAttribute('aria-label', messages[key]);
    });

    const select = document.getElementById('siteLocaleSelect');
    if (select && select.value !== loc) select.value = loc;

    if (opts.persist !== false) {
      try { window.localStorage.setItem(STORAGE_KEY, loc); } catch (_) {}
    }
    if (opts.announce) {
      const live = document.getElementById('siteLiveStatus');
      if (live) live.textContent = messages['status.switched'] || '';
    }
    return loc;
  }

  function markCurrentNav() {
    const page = (window.location.pathname.split('/').pop() || 'index.html').toLowerCase();
    document.querySelectorAll('#siteNavLinks a').forEach((link) => {
      const href = (link.getAttribute('href') || '').split('?')[0].split('#')[0].toLowerCase();
      if (href && href === page) {
        link.setAttribute('aria-current', 'page');
      } else {
        link.removeAttribute('aria-current');
      }
    });
  }

  function initNavToggle() {
    const btn = document.getElementById('navToggleBtn');
    const links = document.getElementById('siteNavLinks');
    if (!btn || !links) return;
    btn.addEventListener('click', () => {
      const next = btn.getAttribute('aria-expanded') !== 'true';
      btn.setAttribute('aria-expanded', next ? 'true' : 'false');
      links.classList.toggle('is-open', next);
    });
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && links.classList.contains('is-open')) {
        btn.setAttribute('aria-expanded', 'false');
        links.classList.remove('is-open');
        btn.focus();
      }
    });
  }

  function initLocaleSelect() {
    const select = document.getElementById('siteLocaleSelect');
    if (!select) return;
    if (!select.options.length) {
      for (const code of SUPPORTED) {
        const opt = document.createElement('option');
        opt.value = code;
        opt.textContent = LOCALE_LABELS[code] || code;
        select.appendChild(opt);
      }
    }
    select.addEventListener('change', (ev) => {
      applyLocale(ev.target.value, { persist: true, announce: true });
    });
  }

  window.__ROSHI_SITE_I18N__ = {
    SUPPORTED,
    DICT,
    normalizeLocaleTag,
    resolvePreferredLocale,
    applyLocale,
  };

  function boot() {
    initLocaleSelect();
    initNavToggle();
    markCurrentNav();
    applyLocale(resolvePreferredLocale(), { persist: false, announce: false });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
