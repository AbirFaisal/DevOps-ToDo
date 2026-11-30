(() => {
  'use strict';

  const TOKEN_KEY = 'devopstodo.token';
  const PROJECT_KEY = 'devopstodo.project';
  const PALETTE = ['sky', 'mineral', 'olive', 'pencil', 'poppy', 'fig', 'plum'];

  const ICONS = {
    chevron:
      '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
      'stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M6 7L8 9L10 7"/></svg>',
    check:
      '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
      'stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M2.9 8.2L6.2 11.5L13.1 4.6"/></svg>',
    close:
      '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
      'stroke-width="1.4" stroke-linecap="round" aria-hidden="true">' +
      '<path d="M4 4l8 8M12 4l-8 8"/></svg>',
    edit:
      '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
      'stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M5.9 12.5L3.8 13.2C3.4 13.3 3.1 13.4 3 13.4C2.8 13.3 2.7 13.2 2.7 13C2.6 12.9 2.7 12.7 2.8 12.2L3.5 10.1C3.5 10 3.6 9.8 3.6 9.7C3.7 9.6 3.7 9.5 3.8 9.4C3.8 9.3 3.9 9.3 4.1 9.1L9.8 3.4C10.1 3.1 10.3 2.9 10.4 2.8C10.9 2.6 11.5 2.6 11.9 2.8C12.1 2.9 12.3 3.1 12.6 3.4C12.9 3.7 13.1 3.9 13.2 4.1C13.4 4.5 13.4 5.1 13.2 5.6C13.1 5.7 12.9 5.9 12.6 6.2L6.9 11.9C6.7 12.1 6.7 12.2 6.6 12.2C6.5 12.3 6.4 12.3 6.3 12.4C6.2 12.4 6.1 12.5 5.9 12.5Z"/></svg>',
    trash:
      '<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
      'stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M2.8 4.2H13.2M6.2 4.2V3.1C6.2 2.6 6.6 2.2 7.1 2.2H8.9C9.4 2.2 9.8 2.6 9.8 3.1V4.2M4.3 4.2L4.8 12.3C4.8 13 5.4 13.6 6.1 13.6H9.9C10.6 13.6 11.2 13 11.2 12.3L11.7 4.2M6.7 6.8V11M9.3 6.8V11"/></svg>',
  };

  const state = {
    token: localStorage.getItem(TOKEN_KEY) || '',
    user: null,
    meta: null,
    projects: [],
    issues: [],
    users: [],
    tokens: [],
    projectId: null,
    view: 'board',
    filters: { q: '', severity: '', status: '' },
  };

  const els = {};
  let activeModal = null;
  let chipMenu = null;
  let toastTimer = null;
  let sessionExpired = false;
  let issuesRequestSeq = 0;
  let pendingRestore = null;
  let branding = null;

  // ------------------------------------------------------------------ boot
  document.addEventListener('DOMContentLoaded', init);

  function init() {
    cacheElements();
    bindEvents();
    loadBranding();
    if (state.token) {
      restoreSession();
    } else {
      showLogin();
    }
  }

  function cacheElements() {
    const ids = [
      'login-view', 'login-form', 'login-username', 'login-password', 'login-error',
      'login-submit', 'login-app-name', 'topbar-wrap', 'app-name', 'user-label',
      'user-menu-btn', 'user-menu', 'menu-user', 'menu-users', 'menu-projects',
      'menu-backup', 'tabs', 'add-project-btn', 'board-view', 'board-title', 'board-subtitle',
      'search-input', 'severity-filter', 'status-filter', 'new-issue-btn',
      'issues-body', 'issues-empty', 'users-view', 'users-body',
      'users-empty', 'new-user-btn', 'projects-view', 'projects-body',
      'projects-empty', 'new-project-btn', 'tokens-view', 'tokens-body',
      'tokens-empty', 'new-token-btn', 'token-note', 'modal-root', 'toast',
      'backup-view', 'download-backup-btn', 'choose-backup-btn', 'restore-file',
      'restore-preview', 's3-backup-card', 's3-status', 's3-run-btn',
    ];
    for (const id of ids) {
      const camel = id.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      els[camel] = document.getElementById(id);
    }
    els.issuesTable = document.querySelector('.issues-table');
  }

  function bindEvents() {
    els.loginForm.addEventListener('submit', handleLogin);
    els.newIssueBtn.addEventListener('click', () => openIssueModal());
    els.newUserBtn.addEventListener('click', () => openUserModal());
    els.newProjectBtn.addEventListener('click', () => openProjectModal());
    els.addProjectBtn.addEventListener('click', () => openProjectModal());
    els.newTokenBtn.addEventListener('click', () => openTokenModal());
    els.downloadBackupBtn.addEventListener('click', downloadBackup);
    els.chooseBackupBtn.addEventListener('click', () => els.restoreFile.click());
    els.restoreFile.addEventListener('change', handleRestoreFile);
    els.s3RunBtn.addEventListener('click', runS3Backup);

    els.searchInput.addEventListener('input', () => {
      state.filters.q = els.searchInput.value;
      renderIssues();
    });
    els.severityFilter.addEventListener('change', () => {
      state.filters.severity = els.severityFilter.value;
      renderIssues();
    });
    els.statusFilter.addEventListener('change', () => {
      state.filters.status = els.statusFilter.value;
      renderIssues();
    });

    els.userMenuBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      const willOpen = els.userMenu.hidden;
      els.userMenu.hidden = !willOpen;
      els.userMenuBtn.setAttribute('aria-expanded', String(willOpen));
    });
    els.userMenu.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-action]');
      if (!button) return;
      closeUserMenu();
      navigate(button.dataset.action);
    });

    document.addEventListener('click', () => {
      closeChipMenu();
      closeUserMenu();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      if (activeModal) {
        activeModal.close();
      } else if (chipMenu) {
        closeChipMenu();
      } else if (!els.userMenu.hidden) {
        closeUserMenu();
      }
    });
    window.addEventListener('resize', closeChipMenu);
    window.addEventListener('scroll', closeChipMenu, true);
  }

  // ------------------------------------------------------------------- api
  async function api(path, options = {}) {
    const { method = 'GET', body } = options;
    const headers = { Accept: 'application/json' };
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    let payload;
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      payload = JSON.stringify(body);
    }

    let response;
    try {
      response = await fetch(path, { method, headers, body: payload });
    } catch (_err) {
      throw new Error('Network error — is the server running?');
    }

    if (response.status === 401 && state.token) {
      handleExpiredSession();
      throw new Error('Your session expired. Please sign in again.');
    }
    if (response.status === 204) return null;

    const text = await response.text();
    let data = null;
    if (text) {
      try { data = JSON.parse(text); } catch (_err) { data = null; }
    }
    if (!response.ok) {
      throw new Error(extractError(data, response.status));
    }
    return data;
  }

  function extractError(data, status) {
    if (!data) return `Request failed (${status})`;
    if (typeof data.detail === 'string') return data.detail;
    if (Array.isArray(data.detail)) {
      return data.detail
        .map((item) => {
          const where = Array.isArray(item.loc) ? item.loc.slice(1).join('.') : '';
          return where ? `${where}: ${item.msg}` : item.msg;
        })
        .join('; ');
    }
    if (typeof data.error === 'string') return data.error;
    return `Request failed (${status})`;
  }

  // -------------------------------------------------------------- sessions
  async function restoreSession() {
    sessionExpired = false;
    try {
      state.user = await api('/api/auth/me');
      state.meta = await api('/api/meta');
      applyMeta();
      await loadProjects();
      showApp();
      const saved = Number(sessionStorage.getItem(PROJECT_KEY) || 0);
      const target = state.projects.find((project) => project.id === saved) || state.projects[0];
      if (target) await openProject(target.id);
      else showNoProjects();
    } catch (err) {
      if (!sessionExpired) {
        clearSession();
        showLogin();
        setLoginError(err.message);
      }
    }
  }

  async function handleLogin(event) {
    event.preventDefault();
    const username = els.loginUsername.value.trim();
    const password = els.loginPassword.value;
    if (!username || !password) {
      setLoginError('Enter a username and password.');
      return;
    }
    setLoginError('');
    setBusy(els.loginSubmit, true);
    try {
      const result = await api('/api/auth/login', {
        method: 'POST',
        body: { username, password },
      });
      sessionExpired = false;
      state.token = result.access_token;
      localStorage.setItem(TOKEN_KEY, state.token);
      state.user = result.user;
      state.meta = await api('/api/meta');
      applyMeta();
      await loadProjects();
      els.loginForm.reset();
      showApp();
      const target = state.projects[0];
      if (target) await openProject(target.id);
      else showNoProjects();
      toast(`Signed in as ${state.user.username}`, 'success');
    } catch (err) {
      setLoginError(err.message);
    } finally {
      setBusy(els.loginSubmit, false);
    }
  }

  function handleExpiredSession() {
    const wasSignedIn = Boolean(state.user);
    sessionExpired = true;
    clearSession();
    closeChipMenu();
    closeUserMenu();
    if (activeModal) activeModal.close();
    showLogin();
    if (wasSignedIn) setLoginError('Your session expired. Please sign in again.');
  }

  function clearSession() {
    state.token = '';
    state.user = null;
    state.projects = [];
    state.issues = [];
    state.users = [];
    state.tokens = [];
    state.projectId = null;
    localStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(PROJECT_KEY);
  }

  function logout(notify) {
    const wasSignedIn = Boolean(state.user);
    clearSession();
    closeChipMenu();
    closeUserMenu();
    if (activeModal) activeModal.close();
    showLogin();
    if (notify && wasSignedIn) toast('Signed out', 'success');
  }

  function appTitle() {
    const name = branding?.app_name || state.meta?.app_name || 'DevOps ToDo';
    const company = (branding?.company_name ?? state.meta?.company_name ?? '').trim();
    return company ? `${name} - ${company}` : name;
  }

  function applyBranding() {
    const title = appTitle();
    if (els.appName) els.appName.textContent = title;
    if (els.loginAppName) els.loginAppName.textContent = title;
    if (!state.user) document.title = title;
  }

  async function loadBranding() {
    try {
      branding = await api('/api/meta/public');
      applyBranding();
    } catch (_err) {
      // Keep the static fallback title when branding is unavailable.
    }
  }

  function showLogin() {
    els.topbarWrap.hidden = true;
    hideViews();
    els.loginView.hidden = false;
    els.loginError.hidden = true;
    document.title = 'Sign in · ' + appTitle();
    els.loginUsername.focus();
  }

  function showApp() {
    els.loginView.hidden = true;
    els.topbarWrap.hidden = false;
    const name = state.user.display_name || state.user.username;
    els.userLabel.textContent = name;
    els.menuUser.textContent = '';
    els.menuUser.append(
      el('strong', { text: name }),
      el('span', { text: `@${state.user.username} · ${state.user.role}` })
    );
    const admin = isAdmin();
    els.menuUsers.hidden = !admin;
    els.menuProjects.hidden = !admin;
    els.menuBackup.hidden = !admin;
    els.addProjectBtn.hidden = !admin;
    els.newProjectBtn.hidden = !admin;
    renderTabs();
    if (!admin && ['users', 'projects', 'backup'].includes(state.view)) {
      showView('board');
    }
  }

  function setLoginError(message) {
    els.loginError.textContent = message || '';
    els.loginError.hidden = !message;
  }

  // ------------------------------------------------------------------ meta
  function applyMeta() {
    if (!state.meta) return;
    const title = appTitle();
    els.appName.textContent = title;
    els.loginAppName.textContent = title;
    populateFilter(els.severityFilter, 'All severities', state.meta.severities, state.filters.severity);
    populateFilter(els.statusFilter, 'All statuses', state.meta.statuses, state.filters.status);
    els.tokenNote.textContent = '';
    if (state.meta.mcp_path) {
      els.tokenNote.append(
        el('span', { text: 'MCP endpoint: ' }),
        el('code', { text: `${location.origin}${state.meta.mcp_path}` }),
        el('span', { text: ' — send ' }),
        el('code', { text: 'Authorization: Bearer <token>' }),
        el('span', { text: ' from your agent client.' })
      );
    } else {
      els.tokenNote.append(
        el('span', { text: 'The built-in MCP server is disabled in config.yaml. ' }),
        el('span', { text: 'Tokens still work as REST API bearer credentials.' })
      );
    }
    document.title = appTitle();
  }

  function populateFilter(select, allLabel, options, current) {
    select.textContent = '';
    select.append(new Option(allLabel, ''));
    for (const option of options) select.append(new Option(option, option));
    select.value = options.includes(current) ? current : '';
  }

  function isAdmin() {
    return Boolean(state.user && state.user.role === 'admin');
  }

  // -------------------------------------------------------------- projects
  async function loadProjects() {
    state.projects = await api('/api/projects');
    renderTabs();
    return state.projects;
  }

  function currentProject() {
    return state.projects.find((project) => project.id === state.projectId) || null;
  }

  function renderTabs() {
    els.tabs.textContent = '';
    for (const project of state.projects) {
      const active = state.view === 'board' && project.id === state.projectId;
      const tab = el('button', {
        type: 'button',
        class: 'tab' + (active ? ' active' : ''),
        title: project.description || project.name,
      });
      tab.append(
        el('span', { text: project.name }),
        el('span', { class: 'tab-count', text: String(project.issue_count || 0) })
      );
      tab.addEventListener('click', () => openProject(project.id));
      els.tabs.append(tab);
    }
    els.addProjectBtn.hidden = !isAdmin();
  }

  async function openProject(projectId) {
    const project = state.projects.find((item) => item.id === projectId);
    if (!project) {
      showNoProjects();
      return;
    }
    state.projectId = project.id;
    sessionStorage.setItem(PROJECT_KEY, String(project.id));
    showView('board');
    els.boardTitle.textContent = project.name;
    els.newIssueBtn.hidden = false;
    els.issuesTable.hidden = false;
    document.title = `${project.name} · ${appTitle()}`;
    await loadIssues();
  }

  function showNoProjects() {
    state.projectId = null;
    showView('board');
    els.boardTitle.textContent = 'No projects yet';
    els.boardSubtitle.textContent = isAdmin()
      ? 'Create a project to start tracking issues.'
      : 'An admin needs to create a project before issues can be tracked.';
    els.issuesTable.hidden = true;
    els.newIssueBtn.hidden = true;
    els.issuesBody.textContent = '';
    els.issuesEmpty.textContent = '';
    els.issuesEmpty.hidden = false;
    els.issuesEmpty.append(
      el('p', {
        text: isAdmin() ? 'Projects become tabs in the bar above.' : 'Check back after an admin creates a project.',
      })
    );
    if (isAdmin()) {
      const button = el('button', { type: 'button', class: 'btn btn-primary', text: 'Create project' });
      button.addEventListener('click', () => openProjectModal());
      els.issuesEmpty.append(button);
    }
    renderTabs();
  }

  function showView(view) {
    state.view = view;
    hideViews();
    const map = {
      board: els.boardView,
      users: els.usersView,
      projects: els.projectsView,
      tokens: els.tokensView,
      backup: els.backupView,
    };
    if (map[view]) map[view].hidden = false;
    els.loginView.hidden = true;
    renderTabs();
  }

  function hideViews() {
    for (const node of [els.loginView, els.boardView, els.usersView, els.projectsView, els.tokensView, els.backupView]) {
      if (node) node.hidden = true;
    }
  }

  // ---------------------------------------------------------------- issues
  async function loadIssues() {
    const projectId = state.projectId;
    if (!projectId) return;
    const requestId = ++issuesRequestSeq;
    try {
      const limit = state.meta?.page_size || 200;
      const issues = await api(`/api/projects/${projectId}/issues?limit=${limit}`);
      if (requestId !== issuesRequestSeq || state.projectId !== projectId) return;
      state.issues = issues;
      renderIssues();
    } catch (err) {
      if (requestId !== issuesRequestSeq || state.projectId !== projectId) return;
      toast(err.message, 'error');
    }
  }

  function renderIssues() {
    const project = currentProject();
    if (!project) return;
    const filtered = filterIssues();
    els.issuesBody.textContent = '';

    for (const issue of filtered) {
      els.issuesBody.append(issueRow(issue));
    }

    const total = state.issues.length;
    if (total === 0) {
      els.issuesEmpty.hidden = false;
      els.issuesEmpty.textContent = '';
      els.issuesEmpty.append(el('p', { text: 'No issues yet.' }));
      const button = el('button', { type: 'button', class: 'btn btn-primary', text: 'Create the first issue' });
      button.addEventListener('click', () => openIssueModal());
      els.issuesEmpty.append(button);
    } else if (filtered.length === 0) {
      els.issuesEmpty.hidden = false;
      els.issuesEmpty.textContent = 'No issues match the current filters.';
    } else {
      els.issuesEmpty.hidden = true;
    }

    const parts = [];
    if (project.description) parts.push(project.description);
    const projectTotal = Math.max(total, Number(project.issue_count || 0));
    if (projectTotal > total) {
      parts.push(`showing first ${total} of ${projectTotal} issues`);
    } else {
      parts.push(`${total} issue${total === 1 ? '' : 's'}`);
    }
    if (filtered.length !== total) parts.push(`${filtered.length} shown`);
    parts.push(project.key);
    els.boardSubtitle.textContent = parts.join(' · ');
  }

  function filterIssues() {
    const query = state.filters.q.trim().toLowerCase();
    return state.issues.filter((issue) => {
      if (state.filters.severity && issue.severity !== state.filters.severity) return false;
      if (state.filters.status && issue.status !== state.filters.status) return false;
      if (!query) return true;
      return [issue.ref, issue.finding, issue.repro]
        .some((value) => String(value || '').toLowerCase().includes(query));
    });
  }

  function issueRow(issue) {
    const tr = el('tr', { 'data-id': String(issue.id) });

    const severityCell = el('td');
    severityCell.append(makeChip(issue, 'severity'));

    const idCell = el('td');
    idCell.append(el('span', { class: 'issue-id', text: issue.ref }));

    const findingCell = editableTextCell(issue, 'finding');
    const reproCell = editableTextCell(issue, 'repro');

    const statusCell = el('td');
    statusCell.append(makeChip(issue, 'status'));

    const actionsCell = el('td', { class: 'col-actions' });
    const actions = el('div', { class: 'row-actions' });
    const editButton = iconButton(ICONS.edit, `Edit ${issue.ref}`);
    editButton.addEventListener('click', () => openIssueModal(issue));
    const deleteButton = iconButton(ICONS.trash, `Delete ${issue.ref}`, true);
    deleteButton.addEventListener('click', () => openDeleteIssueModal(issue));
    actions.append(editButton, deleteButton);
    actionsCell.append(actions);

    tr.append(severityCell, idCell, findingCell, reproCell, statusCell, actionsCell);
    return tr;
  }

  // ------------------------------------------------------ inline cell edit
  const TEXT_CELLS = {
    finding: {
      label: 'finding',
      className: 'cell-edit finding-text',
      maxlength: 300,
      multiline: false,
      empty: '—',
    },
    repro: {
      label: 'details',
      className: 'cell-edit repro-text details-text',
      maxlength: 1000,
      multiline: true,
      empty: '—',
    },
  };

  function editableTextCell(issue, field) {
    const config = TEXT_CELLS[field];
    const cell = el('td', field === 'repro' ? { class: 'col-repro' } : {});
    const value = String(issue[field] || '');
    const display = el('button', {
      type: 'button',
      class: config.className + (value ? '' : ' is-empty'),
      text: value || config.empty,
      title: value,
      'aria-label': `Edit ${config.label} for ${issue.ref}`,
    });
    display.addEventListener('click', () => startCellEdit(cell, display, issue, field, config));
    cell.append(display);
    return cell;
  }

  function detailsRows(text) {
    return Math.min(6, Math.max(2, String(text || '').split('\n').length));
  }

  function autosizeDetails(editor) {
    if (editor.tagName !== 'TEXTAREA') return;
    editor.style.height = 'auto';
    editor.style.height = `${Math.min(editor.scrollHeight + 2, 240)}px`;
  }

  function startCellEdit(cell, display, issue, field, config) {
    if (cell.dataset.editing === 'true') return;
    const original = String(issue[field] || '');
    const editor = el(config.multiline ? 'textarea' : 'input', {
      class: 'cell-editor',
      maxlength: String(config.maxlength),
      'aria-label': `${config.label} for ${issue.ref}`,
    });
    if (config.multiline) editor.setAttribute('rows', String(detailsRows(original)));
    editor.value = original;
    if (!config.multiline) editor.classList.add('finding-text');

    display.hidden = true;
    cell.dataset.editing = 'true';
    cell.append(editor);
    autosizeDetails(editor);
    editor.focus();
    editor.select();

    let closed = false;

    const restore = (focusDisplay) => {
      closed = true;
      delete cell.dataset.editing;
      editor.remove();
      display.hidden = false;
      if (focusDisplay) display.focus();
    };

    const cancel = (focusDisplay) => {
      if (closed) return;
      restore(focusDisplay);
    };

    const commit = async (focusDisplay) => {
      if (closed) return;
      const next = editor.value.trim();
      if (field === 'finding' && !next) {
        toast('Finding cannot be empty', 'error');
        editor.focus();
        return;
      }
      if (next === original.trim()) {
        restore(focusDisplay);
        return;
      }
      closed = true;
      editor.disabled = true;
      try {
        const updated = await api(`/api/issues/${issue.id}`, {
          method: 'PATCH',
          body: { [field]: next },
        });
        const stored = state.issues.find((item) => item.id === issue.id);
        if (stored) Object.assign(stored, updated);
        const text = String(updated[field] || '');
        display.textContent = text || config.empty;
        display.title = text;
        display.classList.toggle('is-empty', !text);
        restore(focusDisplay);
        if (state.filters.q.trim()) renderIssues();
        toast(`Updated ${updated.ref}`, 'success');
      } catch (err) {
        restore(focusDisplay);
        toast(err.message, 'error');
      }
    };

    editor.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        cancel(true);
        return;
      }
      const save = event.key === 'Enter'
        && (!config.multiline || event.metaKey || event.ctrlKey);
      if (save) {
        event.preventDefault();
        commit(true);
      }
    });
    if (config.multiline) {
      editor.addEventListener('input', () => autosizeDetails(editor));
    }
    editor.addEventListener('blur', () => {
      if (closed) return;
      if (field === 'finding' && !editor.value.trim()) {
        cancel(false);
        toast('Finding cannot be empty', 'error');
        return;
      }
      commit(false);
    });
  }

  function makeChip(issue, field) {
    const options = field === 'severity' ? state.meta.severities : state.meta.statuses;
    const value = issue[field];
    const color = chipColor(options, value);
    const button = el('button', {
      type: 'button',
      class: `ldoc-chip dd-c-${color}`,
      'aria-haspopup': 'listbox',
      'aria-expanded': 'false',
      title: `Change ${field}`,
    });
    button.append(el('span', { class: 't', text: value }), el('span', { class: 'car', html: ICONS.chevron }));
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      openChipMenu(button, options, value, async (next) => {
        try {
          const updated = await api(`/api/issues/${issue.id}`, {
            method: 'PATCH',
            body: { [field]: next },
          });
          const stored = state.issues.find((item) => item.id === issue.id);
          if (stored) Object.assign(stored, updated);
          renderIssues();
          toast(`${issue.ref} ${field} set to ${next}`, 'success');
        } catch (err) {
          toast(err.message, 'error');
        }
      });
    });
    return button;
  }

  function chipColor(options, value) {
    const index = indexOfIgnoreCase(options, value);
    return PALETTE[(index < 0 ? 0 : index) % PALETTE.length];
  }

  function openChipMenu(anchor, options, current, onPick) {
    closeChipMenu();
    const menu = el('div', { class: 'chip-pop', role: 'listbox', 'aria-label': 'Choose value' });
    options.forEach((option) => {
      const selected = option === current;
      const row = el('div', {
        class: 'chip-option' + (selected ? ' selected' : ''),
        role: 'option',
        'aria-selected': selected ? 'true' : 'false',
      });
      row.append(
        el('span', { class: `chip-dot dd-c-${chipColor(options, option)}` }),
        el('span', { class: 'lbl', text: option })
      );
      if (selected) row.append(el('span', { class: 'check', html: ICONS.check }));
      row.addEventListener('click', (event) => {
        event.stopPropagation();
        closeChipMenu();
        if (!selected) onPick(option);
      });
      menu.append(row);
    });
    document.body.append(menu);
    positionPopover(menu, anchor);
    anchor.setAttribute('aria-expanded', 'true');
    chipMenu = { menu, anchor };
  }

  function closeChipMenu() {
    if (!chipMenu) return;
    chipMenu.anchor.setAttribute('aria-expanded', 'false');
    chipMenu.menu.remove();
    chipMenu = null;
  }

  function positionPopover(popover, anchor) {
    const anchorRect = anchor.getBoundingClientRect();
    popover.style.visibility = 'hidden';
    popover.style.left = '0px';
    popover.style.top = '0px';
    const popRect = popover.getBoundingClientRect();
    let top = anchorRect.bottom + 4;
    if (top + popRect.height > window.innerHeight - 8) {
      top = Math.max(8, anchorRect.top - 4 - popRect.height);
    }
    let left = Math.min(anchorRect.left, window.innerWidth - popRect.width - 8);
    left = Math.max(8, left);
    popover.style.top = `${Math.round(top)}px`;
    popover.style.left = `${Math.round(left)}px`;
    popover.style.visibility = '';
  }

  function openIssueModal(issue = null) {
    if (!state.projectId) return;
    const isEdit = Boolean(issue);
    const modal = createModal(isEdit ? 'Edit issue' : 'New issue');

    const form = el('form', { class: 'form', novalidate: 'novalidate' });
    if (isEdit) {
      form.append(
        el(
          'div',
          { class: 'modal-meta' },
          el('span', { class: 'ref', text: issue.ref }),
          el('span', { text: `Created ${formatDate(issue.created_at)}${issue.created_by_name ? ` by ${issue.created_by_name}` : ''}` }),
          el('span', { text: `Updated ${formatDate(issue.updated_at)}${issue.updated_by_name ? ` by ${issue.updated_by_name}` : ''}` })
        )
      );
    }

    const finding = el('input', {
      name: 'finding',
      maxlength: '300',
      required: 'required',
      placeholder: 'What is wrong?',
    });
    if (isEdit) finding.value = issue.finding;

    const severity = selectInput(
      'severity',
      state.meta.severities,
      isEdit ? issue.severity : state.meta.severities[0],
      isEdit
    );
    const status = selectInput(
      'status',
      state.meta.statuses,
      isEdit ? issue.status : state.meta.statuses[0],
      isEdit
    );

    const repro = el('textarea', {
      name: 'repro',
      rows: '3',
      maxlength: '1000',
      placeholder: 'Short detail, e.g. “Deploy, then refresh the dashboard”',
    });
    if (isEdit) repro.value = issue.repro;

    const error = el('p', { class: 'form-error', hidden: 'hidden' });

    form.append(
      field('Finding', finding),
      el('div', { class: 'field-row' }, field('Severity', severity), field('Status', status)),
      field('Details', repro),
      error,
      el('button', { type: 'submit', hidden: 'hidden' })
    );

    modal.body.append(form);

    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const save = el('button', { type: 'submit', class: 'btn btn-primary', text: isEdit ? 'Save changes' : 'Create issue' });
    modal.footer.append(cancel, save);

    const submit = async () => {
      error.hidden = true;
      const payload = {
        finding: finding.value.trim(),
        repro: repro.value.trim(),
        severity: severity.value,
        status: status.value,
      };
      if (!payload.finding) {
        showFormError(error, 'Finding is required.');
        finding.focus();
        return;
      }
      setBusy(save, true);
      try {
        if (isEdit) {
          const patch = {};
          if (payload.finding !== issue.finding) patch.finding = payload.finding;
          if (payload.repro !== (issue.repro || '')) patch.repro = payload.repro;
          if (payload.severity !== issue.severity) patch.severity = payload.severity;
          if (payload.status !== issue.status) patch.status = payload.status;
          if (Object.keys(patch).length === 0) {
            modal.close();
            return;
          }
          const updated = await api(`/api/issues/${issue.id}`, { method: 'PATCH', body: patch });
          const index = state.issues.findIndex((item) => item.id === issue.id);
          if (index >= 0) state.issues[index] = updated;
          modal.close();
          renderIssues();
          toast(`Updated ${updated.ref}`, 'success');
        } else {
          const created = await api(`/api/projects/${state.projectId}/issues`, { method: 'POST', body: payload });
          state.issues.push(created);
          await refreshProjectCounts();
          modal.close();
          renderIssues();
          toast(`Created ${created.ref}`, 'success');
        }
      } catch (err) {
        showFormError(error, err.message);
      } finally {
        setBusy(save, false);
      }
    };

    form.addEventListener('submit', (event) => {
      event.preventDefault();
      submit();
    });
    save.addEventListener('click', (event) => {
      event.preventDefault();
      form.requestSubmit();
    });
    finding.focus();
  }

  function openDeleteIssueModal(issue) {
    const modal = createModal('Delete issue');
    modal.body.append(
      el('p', { text: `Delete ${issue.ref}?` }),
      el('p', { class: 'muted', text: issue.finding }),
      el('p', { class: 'muted', text: 'This cannot be undone.' })
    );
    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const confirm = el('button', { type: 'button', class: 'btn btn-danger', text: 'Delete issue' });
    modal.footer.append(cancel, confirm);

    confirm.addEventListener('click', async () => {
      setBusy(confirm, true);
      try {
        await api(`/api/issues/${issue.id}`, { method: 'DELETE' });
        state.issues = state.issues.filter((item) => item.id !== issue.id);
        await refreshProjectCounts();
        modal.close();
        renderIssues();
        toast(`Deleted ${issue.ref}`, 'success');
      } catch (err) {
        setBusy(confirm, false);
        toast(err.message, 'error');
      }
    });
  }

  async function refreshProjectCounts() {
    try {
      state.projects = await api('/api/projects');
      renderTabs();
      const project = currentProject();
      if (project) {
        els.boardTitle.textContent = project.name;
        renderIssues();
      }
    } catch (_err) {
      // Counts are cosmetic; ignore transient failures.
    }
  }

  // ----------------------------------------------------------------- users
  async function navigate(action) {
    try {
      if (action === 'logout') {
        logout(true);
        return;
      }
      if (action === 'users') {
        await loadUsers();
        showView('users');
        return;
      }
      if (action === 'projects') {
        await loadProjects();
        renderProjects();
        showView('projects');
        return;
      }
      if (action === 'tokens') {
        await loadTokens();
        showView('tokens');
        return;
      }
      if (action === 'backup') {
        resetRestorePreview();
        await loadS3Status();
        showView('backup');
        return;
      }
      if (action === 'board') {
        if (state.projectId) await openProject(state.projectId);
        else if (state.projects[0]) await openProject(state.projects[0].id);
        else showNoProjects();
      }
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function loadUsers() {
    state.users = await api('/api/users');
    renderUsers();
  }

  function renderUsers() {
    els.usersBody.textContent = '';
    els.usersEmpty.hidden = state.users.length > 0;
    for (const user of state.users) {
      const tr = el('tr');
      const usernameCell = el('td');
      usernameCell.append(el('span', { class: 'issue-id', text: user.username }));
      if (user.is_config_admin) {
        usernameCell.append(el('span', { class: 'badge badge-config', text: 'config' }));
      } else if (user.is_config_agent) {
        usernameCell.append(el('span', { class: 'badge badge-config', text: 'MCP' }));
      }
      const nameCell = el('td', { text: user.display_name || '—' });
      const roleCell = el('td');
      roleCell.append(
        el('span', {
          class: 'badge' + (user.role === 'admin' ? ' badge-admin' : ''),
          text: user.role === 'admin' ? 'Admin' : 'User',
        })
      );
      const statusCell = el('td');
      statusCell.append(
        el('span', {
          class: 'badge' + (user.is_active ? '' : ' badge-inactive'),
          text: user.is_active ? 'Active' : 'Inactive',
        })
      );
      const createdCell = el('td', { class: 'muted', text: formatDate(user.created_at) });

      const actionsCell = el('td', { class: 'col-actions' });
      const actions = el('div', { class: 'row-actions' });
      const edit = iconButton(ICONS.edit, `Edit ${user.username}`);
      edit.addEventListener('click', () => openUserModal(user));
      actions.append(edit);
      const deletable = !user.is_config_admin && !user.is_config_agent && user.id !== state.user.id;
      if (deletable) {
        const remove = iconButton(ICONS.trash, `Delete ${user.username}`, true);
        remove.addEventListener('click', () => openDeleteUserModal(user));
        actions.append(remove);
      }
      actionsCell.append(actions);

      tr.append(usernameCell, nameCell, roleCell, statusCell, createdCell, actionsCell);
      els.usersBody.append(tr);
    }
  }

  function openUserModal(user = null) {
    const isEdit = Boolean(user);
    const modal = createModal(isEdit ? 'Edit user' : 'New user');
    const form = el('form', { class: 'form', novalidate: 'novalidate' });

    if (isEdit) {
      form.append(el('div', { class: 'modal-meta' }, el('span', { class: 'ref', text: user.username })));
    }

    const username = el('input', {
      name: 'username',
      maxlength: '32',
      placeholder: 'e.g. jdoe',
      autocomplete: 'off',
    });
    if (isEdit) {
      username.value = user.username;
      username.disabled = true;
    }

    const displayName = el('input', { name: 'display_name', maxlength: '120', placeholder: 'Jane Doe' });
    if (isEdit) displayName.value = user.display_name || '';

    const minPasswordLen = state.meta?.min_password_length || 8;
    const password = el('input', {
      name: 'password',
      type: 'password',
      maxlength: '256',
      autocomplete: 'new-password',
      placeholder: isEdit ? 'Leave blank to keep the current password' : `At least ${minPasswordLen} characters`,
    });

    const role = selectInput('role', ['user', 'admin'], isEdit ? user.role : 'user');

    const active = el('input', { type: 'checkbox', name: 'is_active' });
    active.checked = isEdit ? user.is_active : true;

    const fields = [
      field('Username', username),
      field('Display name', displayName),
      field(isEdit ? 'New password' : 'Password', password),
      field('Role', role),
    ];
    if (isEdit) {
      fields.push(el('label', { class: 'field checkbox-field' }, active, el('span', { text: 'Account is active' })));
    }
    const error = el('p', { class: 'form-error', hidden: 'hidden' });
    fields.push(error);
    fields.push(el('button', { type: 'submit', hidden: 'hidden' }));
    form.append(...fields);

    if (isEdit && (user.is_config_admin || user.is_config_agent)) {
      role.disabled = true;
      active.disabled = true;
      form.append(
        el('p', {
          class: 'field-hint',
          text: user.is_config_admin
            ? 'This account comes from config.yaml. Its role, active state and password are re-applied on server start.'
            : 'The MCP agent account is managed by config.yaml; its role and active state are fixed.',
        })
      );
    }

    modal.body.append(form);
    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const save = el('button', { type: 'submit', class: 'btn btn-primary', text: isEdit ? 'Save changes' : 'Create user' });
    modal.footer.append(cancel, save);

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      error.hidden = true;
      const payload = {
        display_name: displayName.value.trim(),
        password: password.value,
      };
      if (!isEdit) {
        payload.username = username.value.trim();
        payload.role = role.value;
        if (!payload.password) {
          showFormError(error, 'Password is required.');
          password.focus();
          return;
        }
      } else if (user.is_config_admin || user.is_config_agent) {
        delete payload.role;
      } else {
        payload.role = role.value;
        payload.is_active = active.checked;
      }
      if (!payload.password) delete payload.password;
      setBusy(save, true);
      try {
        let saved;
        if (isEdit) {
          saved = await api(`/api/users/${user.id}`, { method: 'PATCH', body: payload });
        } else {
          saved = await api('/api/users', { method: 'POST', body: payload });
        }
        modal.close();
        await loadUsers();
        if (saved.id === state.user.id) {
          state.user = saved;
          showApp();
        }
        toast(isEdit ? `Updated ${saved.username}` : `Created ${saved.username}`, 'success');
      } catch (err) {
        showFormError(error, err.message);
      } finally {
        setBusy(save, false);
      }
    });
    save.addEventListener('click', (event) => {
      event.preventDefault();
      form.requestSubmit();
    });
    (isEdit ? displayName : username).focus();
  }

  function openDeleteUserModal(user) {
    const modal = createModal('Delete user');
    modal.body.append(
      el('p', { text: `Delete ${user.username}?` }),
      el('p', { class: 'muted', text: 'Their API tokens are revoked immediately. Issues they created stay in place.' })
    );
    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const confirm = el('button', { type: 'button', class: 'btn btn-danger', text: 'Delete user' });
    modal.footer.append(cancel, confirm);
    confirm.addEventListener('click', async () => {
      setBusy(confirm, true);
      try {
        await api(`/api/users/${user.id}`, { method: 'DELETE' });
        modal.close();
        await loadUsers();
        toast(`Deleted ${user.username}`, 'success');
      } catch (err) {
        setBusy(confirm, false);
        toast(err.message, 'error');
      }
    });
  }

  // -------------------------------------------------------------- projects
  function renderProjects() {
    els.projectsBody.textContent = '';
    els.projectsEmpty.hidden = state.projects.length > 0;
    for (const project of state.projects) {
      const tr = el('tr');
      const keyCell = el('td');
      keyCell.append(el('span', { class: 'issue-id', text: project.key }));
      const nameCell = el('td', { text: project.name });
      const descriptionCell = el('td');
      descriptionCell.append(el('span', { class: 'repro-text', text: project.description || '—' }));
      const countCell = el('td', { class: 'muted', text: String(project.issue_count || 0) });

      const actionsCell = el('td', { class: 'col-actions' });
      const actions = el('div', { class: 'row-actions' });
      const edit = iconButton(ICONS.edit, `Edit ${project.name}`);
      edit.addEventListener('click', () => openProjectModal(project));
      const remove = iconButton(ICONS.trash, `Delete ${project.name}`, true);
      remove.addEventListener('click', () => openDeleteProjectModal(project));
      actions.append(edit, remove);
      actionsCell.append(actions);

      tr.append(keyCell, nameCell, descriptionCell, countCell, actionsCell);
      els.projectsBody.append(tr);
    }
  }

  function openProjectModal(project = null) {
    const isEdit = Boolean(project);
    const modal = createModal(isEdit ? 'Edit project' : 'New project');
    const form = el('form', { class: 'form', novalidate: 'novalidate' });

    const name = el('input', { name: 'name', maxlength: '80', required: 'required', placeholder: 'e.g. Infrastructure' });
    if (isEdit) name.value = project.name;

    const key = el('input', {
      name: 'key',
      maxlength: '10',
      placeholder: isEdit ? project.key : 'Auto (from name)',
      autocapitalize: 'characters',
    });
    if (isEdit) key.value = project.key;

    const description = el('textarea', { name: 'description', rows: '3', maxlength: '2000' });
    if (isEdit) description.value = project.description || '';

    const error = el('p', { class: 'form-error', hidden: 'hidden' });
    form.append(
      field('Name', name),
      field('Key', key, '2-10 letters/digits, used in issue IDs like INFRA-12. Leave blank to derive it.'),
      field('Description (optional)', description),
      error,
      el('button', { type: 'submit', hidden: 'hidden' })
    );
    modal.body.append(form);

    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const save = el('button', { type: 'submit', class: 'btn btn-primary', text: isEdit ? 'Save changes' : 'Create project' });
    modal.footer.append(cancel, save);

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      error.hidden = true;
      const keyValue = key.value.trim();
      const payload = {
        name: name.value.trim(),
        description: description.value.trim(),
      };
      if (!payload.name) {
        showFormError(error, 'Project name is required.');
        name.focus();
        return;
      }
      if (isEdit && !keyValue) {
        showFormError(error, 'Project key is required.');
        key.focus();
        return;
      }
      if (keyValue) payload.key = keyValue;
      setBusy(save, true);
      try {
        let created = null;
        if (isEdit) {
          await api(`/api/projects/${project.id}`, { method: 'PATCH', body: payload });
          toast(`Updated ${payload.name}`, 'success');
        } else {
          created = await api('/api/projects', { method: 'POST', body: payload });
          toast(`Created ${created.name}`, 'success');
        }
        modal.close();
        const stayOnBoard = state.view === 'board';
        const wasEmpty = !state.projectId;
        await loadProjects();
        renderProjects();
        if (!isEdit && created && stayOnBoard && wasEmpty) {
          await openProject(created.id);
          return;
        }
        if (isEdit && state.projectId === project.id) {
          const refreshed = currentProject();
          if (refreshed) {
            els.boardTitle.textContent = refreshed.name;
            // Reload so issue refs follow a renamed project key.
            await loadIssues();
          }
        }
      } catch (err) {
        showFormError(error, err.message);
      } finally {
        setBusy(save, false);
      }
    });
    save.addEventListener('click', (event) => {
      event.preventDefault();
      form.requestSubmit();
    });
    name.focus();
  }

  function openDeleteProjectModal(project) {
    const modal = createModal('Delete project');
    modal.body.append(
      el('p', { text: `Delete ${project.name} (${project.key})?` }),
      el('p', {
        class: 'muted',
        text: project.issue_count
          ? `This also deletes ${project.issue_count} issue${project.issue_count === 1 ? '' : 's'} in this project. This cannot be undone.`
          : 'This cannot be undone.',
      })
    );
    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const confirm = el('button', { type: 'button', class: 'btn btn-danger', text: 'Delete project' });
    modal.footer.append(cancel, confirm);
    confirm.addEventListener('click', async () => {
      setBusy(confirm, true);
      try {
        await api(`/api/projects/${project.id}`, { method: 'DELETE' });
        modal.close();
        const wasActive = state.projectId === project.id;
        const onBoard = state.view === 'board';
        await loadProjects();
        renderProjects();
        if (wasActive) {
          if (onBoard) {
            if (state.projects[0]) await openProject(state.projects[0].id);
            else showNoProjects();
          } else {
            state.projectId = state.projects[0] ? state.projects[0].id : null;
            if (state.projectId) sessionStorage.setItem(PROJECT_KEY, String(state.projectId));
            else sessionStorage.removeItem(PROJECT_KEY);
          }
        }
        toast(`Deleted ${project.name}`, 'success');
      } catch (err) {
        setBusy(confirm, false);
        toast(err.message, 'error');
      }
    });
  }

  // ---------------------------------------------------------------- tokens
  async function loadTokens() {
    state.tokens = await api('/api/tokens');
    renderTokens();
  }

  function renderTokens() {
    els.tokensBody.textContent = '';
    els.tokensEmpty.hidden = state.tokens.length > 0;
    for (const token of state.tokens) {
      const tr = el('tr');
      tr.append(
        el('td', { text: token.name }),
        el('td', {}, el('code', { text: `${token.prefix}…` })),
        el('td', { class: 'muted', text: formatDate(token.created_at) }),
        el('td', { class: 'muted', text: token.last_used_at ? formatDate(token.last_used_at) : 'Never' })
      );
      const actionsCell = el('td', { class: 'col-actions' });
      const remove = el('button', { type: 'button', class: 'btn btn-sm btn-ghost danger-text', text: 'Revoke' });
      remove.addEventListener('click', () => openRevokeTokenModal(token));
      actionsCell.append(remove);
      tr.append(actionsCell);
      els.tokensBody.append(tr);
    }
  }

  function openTokenModal() {
    const modal = createModal('New API token');
    const form = el('form', { class: 'form', novalidate: 'novalidate' });
    const name = el('input', { maxlength: '80', required: 'required', placeholder: 'e.g. ci-agent' });
    const error = el('p', { class: 'form-error', hidden: 'hidden' });
    form.append(
      field('Token name', name, 'Use a name that identifies the agent or machine.'),
      el('p', { class: 'muted', text: 'The token is shown once and stored as a hash. It acts with your account’s permissions.' }),
      error,
      el('button', { type: 'submit', hidden: 'hidden' })
    );
    modal.body.append(form);
    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const save = el('button', { type: 'submit', class: 'btn btn-primary', text: 'Create token' });
    modal.footer.append(cancel, save);

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      error.hidden = true;
      const value = name.value.trim();
      if (!value) {
        showFormError(error, 'Token name is required.');
        name.focus();
        return;
      }
      setBusy(save, true);
      try {
        const created = await api('/api/tokens', { method: 'POST', body: { name: value } });
        modal.close();
        await loadTokens();
        openTokenRevealModal(created);
      } catch (err) {
        showFormError(error, err.message);
      } finally {
        setBusy(save, false);
      }
    });
    save.addEventListener('click', (event) => {
      event.preventDefault();
      form.requestSubmit();
    });
    name.focus();
  }

  function openTokenRevealModal(token) {
    const modal = createModal('Copy your token');
    modal.body.append(
      el('p', { class: 'muted', text: 'This token will not be shown again. Store it in your agent’s secret configuration.' }),
      el('div', { class: 'token-reveal', text: token.token }),
      el('p', {
        class: 'field-hint',
        text: state.meta?.mcp_path
          ? `Endpoint: ${location.origin}${state.meta.mcp_path} — Authorization: Bearer <token>`
          : 'Use this token as an Authorization: Bearer credential for the REST API.',
      })
    );
    const copy = el('button', { type: 'button', class: 'btn btn-primary', text: 'Copy token' });
    const done = el('button', { type: 'button', class: 'btn', text: 'Done' });
    done.addEventListener('click', modal.close);
    modal.footer.append(done, copy);
    copy.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(token.token);
        copy.textContent = 'Copied';
        toast('Token copied to clipboard', 'success');
      } catch (_err) {
        const range = document.createRange();
        range.selectNodeContents(modal.body.querySelector('.token-reveal'));
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        toast('Select the token and copy it manually', 'error');
      }
    });
  }

  function openRevokeTokenModal(token) {
    const modal = createModal('Revoke token');
    modal.body.append(
      el('p', { text: `Revoke “${token.name}”?` }),
      el('p', { class: 'muted', text: 'Any agent using this token will stop working immediately.' })
    );
    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const confirm = el('button', { type: 'button', class: 'btn btn-danger', text: 'Revoke token' });
    modal.footer.append(cancel, confirm);
    confirm.addEventListener('click', async () => {
      setBusy(confirm, true);
      try {
        await api(`/api/tokens/${token.id}`, { method: 'DELETE' });
        modal.close();
        await loadTokens();
        toast('Token revoked', 'success');
      } catch (err) {
        setBusy(confirm, false);
        toast(err.message, 'error');
      }
    });
  }

  // ---------------------------------------------------------------- backup
  async function downloadBackup() {
    setBusy(els.downloadBackupBtn, true);
    try {
      const response = await fetch('/api/admin/backup', {
        headers: { Accept: 'application/json', Authorization: `Bearer ${state.token}` },
      });
      if (response.status === 401) {
        handleExpiredSession();
        throw new Error('Your session expired. Please sign in again.');
      }
      if (!response.ok) {
        const text = await response.text();
        let data = null;
        try { data = JSON.parse(text); } catch (_err) { data = null; }
        throw new Error(extractError(data, response.status));
      }
      const blob = await response.blob();
      const disposition = response.headers.get('content-disposition') || '';
      const match = /filename="?([^";]+)"?/i.exec(disposition);
      const filename = match ? match[1] : 'devopstodo-backup.json';
      const url = URL.createObjectURL(blob);
      const link = el('a', { href: url, download: filename, hidden: 'hidden' });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast('Backup downloaded', 'success');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      setBusy(els.downloadBackupBtn, false);
    }
  }

  async function handleRestoreFile() {
    const file = els.restoreFile.files && els.restoreFile.files[0];
    els.restoreFile.value = '';
    if (!file) return;

    let payload;
    try {
      payload = JSON.parse(await file.text());
    } catch (_err) {
      resetRestorePreview();
      toast('That file is not valid JSON.', 'error');
      return;
    }

    const tables = payload && payload.tables;
    const shapeOk =
      payload &&
      payload.format === 'devopstodo.backup' &&
      payload.version === 1 &&
      tables &&
      ['users', 'projects', 'issues', 'api_tokens'].every((name) => Array.isArray(tables[name]));
    if (!shapeOk) {
      resetRestorePreview();
      toast('That file is not a DevOps ToDo backup (version 1).', 'error');
      return;
    }

    pendingRestore = { filename: file.name, payload };
    renderRestorePreview(file.name, payload);
  }

  function renderRestorePreview(filename, payload) {
    const tables = payload.tables;
    els.restorePreview.textContent = '';
    els.restorePreview.hidden = false;

    const restore = el('button', {
      type: 'button',
      class: 'btn btn-danger',
      text: 'Restore from this file…',
    });
    restore.addEventListener('click', openRestoreModal);

    els.restorePreview.append(
      el('div', { class: 'restore-file', text: filename }),
      el('div', {
        class: 'restore-meta',
        text:
          `Exported ${formatDate(payload.exported_at)} · ` +
          `${tables.users.length} users · ${tables.projects.length} projects · ` +
          `${tables.issues.length} issues · ${tables.api_tokens.length} tokens`,
      }),
      el('p', { class: 'backup-warning', text: 'Restoring replaces all current data. Download a backup first.' }),
      restore
    );
  }

  function resetRestorePreview() {
    pendingRestore = null;
    if (!els.restorePreview) return;
    els.restorePreview.textContent = '';
    els.restorePreview.hidden = true;
  }

  function openRestoreModal() {
    if (!pendingRestore) return;
    const { filename, payload } = pendingRestore;
    const tables = payload.tables;

    const modal = createModal('Restore backup', { wide: true });
    const input = el('input', {
      autocomplete: 'off',
      autocapitalize: 'characters',
      placeholder: 'RESTORE',
      'aria-label': 'Type RESTORE to confirm',
    });
    const error = el('p', { class: 'form-error', hidden: 'hidden' });

    modal.body.append(
      el('div', { class: 'modal-meta' }, el('span', { text: filename })),
      el('p', {
        class: 'backup-warning',
        text: 'This replaces every user, API token, project and issue in the database.',
      }),
      el('p', {
        class: 'muted',
        text:
          `Exported ${formatDate(payload.exported_at)}. ` +
          `${tables.users.length} users, ${tables.projects.length} projects, ` +
          `${tables.issues.length} issues and ${tables.api_tokens.length} API tokens will be restored.`,
      }),
      el('p', { class: 'muted', text: 'You will be signed out after the restore completes.' }),
      el(
        'label',
        { class: 'field' },
        el('span', { text: 'Type RESTORE to confirm' }),
        input
      ),
      error
    );

    const cancel = el('button', { type: 'button', class: 'btn', text: 'Cancel' });
    cancel.addEventListener('click', modal.close);
    const confirm = el('button', {
      type: 'button',
      class: 'btn btn-danger',
      text: 'Restore backup',
      disabled: 'disabled',
    });
    modal.footer.append(cancel, confirm);

    input.addEventListener('input', () => {
      confirm.disabled = input.value.trim() !== 'RESTORE';
    });

    const submit = async () => {
      if (input.value.trim() !== 'RESTORE') return;
      setBusy(confirm, true);
      error.hidden = true;
      try {
        const result = await api('/api/admin/restore', { method: 'POST', body: payload });
        modal.close();
        resetRestorePreview();
        logout(false);
        setLoginError(
          `Restored ${result.counts.projects} projects and ${result.counts.issues} issues. ` +
            'Sign in again to continue.'
        );
        toast('Backup restored', 'success');
      } catch (err) {
        setBusy(confirm, false);
        showFormError(error, err.message);
      }
    };
    confirm.addEventListener('click', submit);
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        submit();
      }
    });
    input.focus();
  }

  // -------------------------------------------------------------- s3 backup
  async function loadS3Status() {
    if (!els.s3Status) return;
    try {
      const status = await api('/api/admin/backup/s3');
      renderS3Status(status);
    } catch (err) {
      els.s3BackupCard.hidden = false;
      els.s3RunBtn.hidden = true;
      els.s3Status.textContent = '';
      els.s3Status.append(el('p', { class: 'form-error', text: err.message }));
    }
  }

  function s3Row(label, value, extraClass) {
    return el(
      'div',
      { class: 's3-row' },
      el('span', { class: 's3-label', text: label }),
      el('span', {
        class: 's3-value' + (extraClass ? ` ${extraClass}` : ''),
        text: value || '—',
      })
    );
  }

  function renderS3Status(status) {
    els.s3BackupCard.hidden = false;
    els.s3Status.textContent = '';

    if (!status || !status.enabled) {
      els.s3RunBtn.hidden = true;
      els.s3Status.append(
        el('p', {
          class: 'muted',
          text: 'S3 backups are disabled in config.yaml.',
        })
      );
      return;
    }

    const prefix = status.prefix || '';
    const location = `s3://${status.bucket}/${prefix}`;
    const counts = status.last_restore_counts;
    const countText = counts
      ? `${counts.users} users · ${counts.projects} projects · ${counts.issues} issues · ${counts.api_tokens} tokens`
      : '';

    els.s3Status.append(
      s3Row('Bucket', location),
      s3Row('Schedule', `${status.daily_at} ${status.timezone}`),
      s3Row('Next upload', status.next_run_at ? formatDate(status.next_run_at) : ''),
      s3Row(
        'Last upload',
        status.running
          ? 'Upload in progress…'
          : status.last_success_at
            ? `${formatDate(status.last_success_at)} — ${status.last_key || ''}`
            : status.last_error
              ? status.last_error
              : 'Not attempted since server start',
        status.last_error && !status.running ? 's3-error' : ''
      )
    );

    els.s3Status.append(
      el('p', {
        class: 'backup-warning',
        text: 'Every server restart replaces the database with the newest S3 backup before serving requests.',
      })
    );

    const restoreValue = status.last_restore_error
      ? status.last_restore_error
      : status.last_restore_at
        ? `${formatDate(status.last_restore_at)} — ${status.last_restore_key || ''}${countText ? ` (${countText})` : ''}`
        : status.last_restore_note ||
          (status.last_restore_attempt_at ? 'Attempt failed' : 'Not attempted since server start');
    els.s3Status.append(
      s3Row('Startup restore', 'On'),
      s3Row(
        'Last restore',
        restoreValue,
        status.last_restore_error ? 's3-error' : ''
      )
    );

    els.s3RunBtn.hidden = false;
    els.s3RunBtn.disabled = Boolean(status.running);
  }

  async function runS3Backup() {
    setBusy(els.s3RunBtn, true);
    try {
      const result = await api('/api/admin/backup/s3/run', { method: 'POST' });
      toast(`Uploaded ${result.key}`, 'success');
      await loadS3Status();
    } catch (err) {
      toast(err.message, 'error');
      await loadS3Status().catch(() => {});
    } finally {
      setBusy(els.s3RunBtn, false);
    }
  }

  // ----------------------------------------------------------------- modal
  function createModal(title, options = {}) {
    if (activeModal) activeModal.close();
    const wide = Boolean(options.wide);
    const titleId = 'modal-title-' + Math.random().toString(36).slice(2, 8);
    const backdrop = el('div', { class: 'modal-backdrop' });
    const dialog = el('div', {
      class: 'modal' + (wide ? ' modal-wide' : ''),
      role: 'dialog',
      'aria-modal': 'true',
      'aria-labelledby': titleId,
    });
    const closeButton = el('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Close' });
    closeButton.innerHTML = ICONS.close;
    const head = el('div', { class: 'modal-head' }, el('h2', { id: titleId, text: title }), closeButton);
    const body = el('div', { class: 'modal-body' });
    const footer = el('div', { class: 'modal-foot' });
    dialog.append(head, body, footer);
    backdrop.append(dialog);
    els.modalRoot.append(backdrop);
    document.body.classList.add('modal-open');

    const modal = { backdrop, dialog, body, footer, close };
    function close() {
      backdrop.remove();
      document.body.classList.remove('modal-open');
      if (activeModal === modal) activeModal = null;
    }
    closeButton.addEventListener('click', close);
    backdrop.addEventListener('mousedown', (event) => {
      if (event.target === backdrop) close();
    });
    activeModal = modal;
    queueMicrotask(() => {
      if (activeModal !== modal || dialog.contains(document.activeElement)) return;
      const first = dialog.querySelector(
        '.modal-body input:not([type=hidden]):not([disabled]), .modal-body select:not([disabled]), .modal-body textarea, .modal-foot button:not([disabled])'
      );
      if (first) first.focus();
    });
    return modal;
  }

  // ----------------------------------------------------------------- utils
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key === 'html') node.innerHTML = value;
      else if (key === 'value') node.value = value;
      else if (value === true) node.setAttribute(key, '');
      else node.setAttribute(key, String(value));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function field(labelText, control, hint) {
    const label = el('label', { class: 'field' }, el('span', { text: labelText }), control);
    if (hint) label.append(el('span', { class: 'field-hint', text: hint }));
    return label;
  }

  function selectInput(name, options, value, allowCustom = false) {
    const select = el('select', { name });
    const list = allowCustom && value && !options.includes(value) ? [value, ...options] : options;
    for (const option of list) select.append(new Option(option, option));
    select.value = list.includes(value) ? value : list[0];
    return select;
  }

  function iconButton(icon, label, danger = false) {
    const button = el('button', {
      type: 'button',
      class: 'icon-btn' + (danger ? ' danger' : ''),
      'aria-label': label,
      title: label,
    });
    button.innerHTML = icon;
    return button;
  }

  function indexOfIgnoreCase(options, value) {
    const needle = String(value || '').toLowerCase();
    return options.findIndex((option) => option.toLowerCase() === needle);
  }

  function showFormError(node, message) {
    node.textContent = message;
    node.hidden = false;
  }

  function setBusy(button, busy) {
    if (!button) return;
    button.disabled = busy;
    if (busy) {
      button.dataset.label = button.textContent;
      button.textContent = 'Working…';
    } else if (button.dataset.label) {
      button.textContent = button.dataset.label;
      delete button.dataset.label;
    }
  }

  function formatDate(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString(undefined, {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  function toast(message, kind) {
    clearTimeout(toastTimer);
    els.toast.textContent = message;
    els.toast.className = 'toast' + (kind ? ` ${kind}` : '');
    els.toast.hidden = false;
    toastTimer = setTimeout(() => {
      els.toast.hidden = true;
    }, kind === 'error' ? 6500 : 3500);
  }

  function closeUserMenu() {
    els.userMenu.hidden = true;
    els.userMenuBtn.setAttribute('aria-expanded', 'false');
  }
})();
