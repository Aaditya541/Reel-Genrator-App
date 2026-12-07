/**
 * KAALDARSHAN AI STUDIO — Main JavaScript
 * Shared utilities used across all pages.
 */

/* ── 1. Loading Overlay ──────────────────────────────────────── */

/**
 * Show the full-screen loading overlay.
 * @param {string} message - Text shown below the spinner.
 */
function showLoading(message = 'Processing…') {
  const overlay = document.getElementById('loadingOverlay');
  if (!overlay) return;
  const msgEl = overlay.querySelector('.loading-message');
  if (msgEl) msgEl.textContent = message;
  overlay.classList.add('active');
}

/**
 * Hide the full-screen loading overlay.
 */
function hideLoading() {
  const overlay = document.getElementById('loadingOverlay');
  if (overlay) overlay.classList.remove('active');
}

/* ── 2. Toast Notification System ───────────────────────────── */

const _toastIcons = {
  success: '<i class="fas fa-check-circle"></i>',
  error:   '<i class="fas fa-times-circle"></i>',
  warning: '<i class="fas fa-exclamation-triangle"></i>',
  info:    '<i class="fas fa-info-circle"></i>',
};

/**
 * Show a toast notification in the top-right corner.
 * @param {string} message  - Message text.
 * @param {string} type     - 'success' | 'error' | 'warning' | 'info'
 * @param {number} duration - Auto-dismiss delay in ms (0 = no auto-dismiss).
 */
function showToast(message, type = 'info', duration = 4000) {
  let container = document.getElementById('toast-container');
  if (!container) {
    container = document.createElement('div');
    container.id = 'toast-container';
    document.body.appendChild(container);
  }

  const toast = document.createElement('div');
  toast.className = `kd-toast ${type}`;
  toast.innerHTML = `
    <span class="kd-toast-icon">${_toastIcons[type] || _toastIcons.info}</span>
    <span class="kd-toast-body">${message}</span>
    <button class="kd-toast-close" aria-label="Close">&#x2715;</button>
  `;

  const closeBtn = toast.querySelector('.kd-toast-close');
  const dismiss = () => {
    toast.classList.add('hiding');
    setTimeout(() => toast.remove(), 300);
  };
  closeBtn.addEventListener('click', dismiss);

  container.appendChild(toast);

  if (duration > 0) {
    setTimeout(dismiss, duration);
  }

  return toast;
}

/* ── 3. API Call Helper ──────────────────────────────────────── */

/**
 * Fetch wrapper with JSON body, loading overlay on POST, and error handling.
 * @param {string}      url    - Endpoint path.
 * @param {string}      method - HTTP method (default 'GET').
 * @param {Object|null} data   - Request body for POST/PUT.
 * @returns {Promise<Object>} Parsed JSON response.
 * @throws {Error} When response.ok is false.
 */
async function apiCall(url, method = 'GET', data = null) {
  const isPost = ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method.toUpperCase());

  // NOTE: apiCall no longer auto-shows the loading overlay.
  // Each page manages its own loading state to avoid blocking UI interactions.

  try {
    const options = {
      method: method.toUpperCase(),
      headers: { 'Content-Type': 'application/json' },
    };

    if (data !== null && isPost) {
      options.body = JSON.stringify(data);
    }

    const response = await fetch(url, options);

    let parsed;
    try {
      parsed = await response.json();
    } catch (_) {
      parsed = {};
    }

    if (!response.ok) {
      const errMsg = parsed.error || `HTTP ${response.status}: ${response.statusText}`;
      throw new Error(errMsg);
    }

    return parsed;
  } finally {
    // Always ensure the overlay is hidden after any API call
    hideLoading();
  }
}

/* ── 4. Copy to Clipboard ────────────────────────────────────── */

/**
 * Copy text to the clipboard and give the user visual feedback.
 * @param {string}          text     - Text to copy.
 * @param {HTMLElement|null} buttonEl - Optional button that shows 'Copied!' feedback.
 */
function copyToClipboard(text, buttonEl = null) {
  if (!text) return;

  navigator.clipboard.writeText(text).then(() => {
    showToast('Copied to clipboard!', 'success', 2000);

    if (buttonEl) {
      const original = buttonEl.innerHTML;
      buttonEl.innerHTML = '<i class="fas fa-check"></i> Copied!';
      buttonEl.disabled = true;
      setTimeout(() => {
        buttonEl.innerHTML = original;
        buttonEl.disabled = false;
      }, 2000);
    }
  }).catch(() => {
    // Fallback for older browsers
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.cssText = 'position:fixed;top:-9999px;left:-9999px;opacity:0;';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      showToast('Copied to clipboard!', 'success', 2000);
    } catch (_) {
      showToast('Copy failed. Please copy manually.', 'error');
    }
  });
}

/* ── 5. Character Counter ────────────────────────────────────── */

/**
 * Attach a live character counter to a textarea.
 * @param {string} textareaId - ID of the textarea element.
 * @param {string} counterId  - ID of the counter display element.
 * @param {number} maxLength  - Maximum allowed characters.
 */
function initCharCounter(textareaId, counterId, maxLength) {
  const textarea = document.getElementById(textareaId);
  const counter  = document.getElementById(counterId);
  if (!textarea || !counter) return;

  const update = () => {
    const len = textarea.value.length;
    counter.textContent = `${len}/${maxLength}`;
    counter.className = 'char-counter';
    if (len > maxLength * 0.9) counter.classList.add('warning');
    if (len >= maxLength)      counter.classList.add('danger');
  };

  textarea.addEventListener('input', update);
  update();
}

/* ── 6. Auto-resize Textarea ──────────────────���──────────────── */

/**
 * Adjust a textarea's height to fit its content.
 * @param {HTMLTextAreaElement} el
 */
function autoResize(el) {
  el.style.height = 'auto';
  el.style.height = el.scrollHeight + 'px';
}

/* ── 7. Sidebar Toggle ───────────────────────────────────────── */

function initSidebar() {
  const sidebar     = document.querySelector('.sidebar');
  const overlay     = document.querySelector('.mobile-overlay');
  const hamburger   = document.querySelector('.hamburger-btn');

  if (!sidebar) return;

  function openSidebar() {
    sidebar.classList.add('open');
    document.body.classList.add('sidebar-open');
    if (overlay) {
      overlay.style.display = 'block';
      requestAnimationFrame(() => overlay.classList.add('active'));
    }
  }

  function closeSidebar() {
    sidebar.classList.remove('open');
    document.body.classList.remove('sidebar-open');
    if (overlay) {
      overlay.classList.remove('active');
      setTimeout(() => { overlay.style.display = 'none'; }, 300);
    }
  }

  if (hamburger) {
    hamburger.addEventListener('click', () => {
      sidebar.classList.contains('open') ? closeSidebar() : openSidebar();
    });
  }

  if (overlay) {
    overlay.addEventListener('click', closeSidebar);
  }

  // Close sidebar when a nav link is clicked on mobile
  sidebar.querySelectorAll('.nav-link').forEach(link => {
    link.addEventListener('click', () => {
      if (window.innerWidth <= 768) closeSidebar();
    });
  });
}

/* ── 8. Active Nav Link Highlighting ────────────────────────── */

function setActiveNav() {
  const path = window.location.pathname.replace(/\/$/, '') || '/';
  document.querySelectorAll('.sidebar-nav .nav-link').forEach(link => {
    const href = link.getAttribute('href') || '';
    const normalizedHref = href.replace(/\/$/, '') || '/';

    // Exact match, or sub-path match for non-root paths
    const isActive = normalizedHref === '/'
      ? path === '/'
      : (path === normalizedHref || path.startsWith(normalizedHref + '/'));

    if (isActive) {
      link.classList.add('active');
    } else {
      link.classList.remove('active');
    }
  });
}

/* ── 9. Confirm Delete ───────────────────────────────────────── */

/**
 * Show a confirmation dialog before executing a delete action.
 * @param {string}   message  - Confirmation question.
 * @param {Function} callback - Called if user confirms.
 */
function confirmDelete(message, callback) {
  if (window.confirm(message || 'Are you sure you want to delete this? This action cannot be undone.')) {
    callback();
  }
}

/* ── 10. Format Date ─────────────────────────────────────────── */

/**
 * Convert an ISO or SQL date string to a human-readable format.
 * @param {string} dateString
 * @returns {string}
 */
function formatDate(dateString) {
  if (!dateString) return '–';
  try {
    const date = new Date(dateString);
    if (isNaN(date.getTime())) return dateString;
    return date.toLocaleDateString('en-IN', {
      day:   'numeric',
      month: 'short',
      year:  'numeric',
      hour:  '2-digit',
      minute: '2-digit',
    });
  } catch (_) {
    return dateString;
  }
}

/* ── 11. Toggle Button Group ─────────────────────────────────── */

/**
 * Wire up a group of buttons so only one can be active at a time.
 * @param {string}   groupSelector - CSS selector for the button group container.
 * @param {Function} onChange      - Called with the active button's data-value.
 */
function initButtonGroup(groupSelector, onChange) {
  const group = document.querySelector(groupSelector);
  if (!group) return;

  group.querySelectorAll('button, [role="button"]').forEach(btn => {
    btn.addEventListener('click', () => {
      group.querySelectorAll('button, [role="button"]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      if (onChange) onChange(btn.dataset.value || btn.textContent.trim());
    });
  });
}

/* ── 12. Escape HTML ─────────────────────────────────────────── */

/**
 * Escape a string for safe insertion into HTML.
 * @param {string} str
 * @returns {string}
 */
function escapeHtml(str) {
  const div = document.createElement('div');
  div.appendChild(document.createTextNode(str));
  return div.innerHTML;
}

/* ── 13. Download JSON ───────────────────────────────────────── */

/**
 * Trigger a browser download of a JSON object as a .json file.
 * @param {Object} data     - Data to serialize.
 * @param {string} filename - File name (default 'export.json').
 */
function downloadJSON(data, filename = 'export.json') {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url  = URL.createObjectURL(blob);
  const a    = document.createElement('a');
  a.href     = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

/* ── 14. Status Badge Helper ─────────────────────────────────── */

/**
 * Return an HTML badge span for a project status string.
 * @param {string} status
 * @returns {string} HTML string.
 */
function statusBadge(status) {
  const map = {
    draft:    'badge-status-draft',
    active:   'badge-status-active',
    complete: 'badge-status-complete',
  };
  const cls = map[status] || 'badge-status-draft';
  return `<span class="${cls}">${escapeHtml(status)}</span>`;
}

/* ── 15. DOMContentLoaded Init ───────────────────────────────── */

document.addEventListener('DOMContentLoaded', function () {
  // Always clear the loading overlay on page load (clears any stuck state)
  hideLoading();

  // Sidebar toggle
  initSidebar();

  // Highlight active nav link
  setActiveNav();

  // Auto-resize all textareas with [data-autoresize]
  document.querySelectorAll('textarea[data-autoresize]').forEach(ta => {
    autoResize(ta);
    ta.addEventListener('input', () => autoResize(ta));
  });

  // Character counters: <textarea data-maxlength="200" data-counter="counterId">
  document.querySelectorAll('textarea[data-maxlength]').forEach(ta => {
    const counterId = ta.dataset.counter;
    const maxLength = parseInt(ta.dataset.maxlength, 10);
    if (counterId && maxLength) {
      initCharCounter(ta.id, counterId, maxLength);
    }
  });

  // Keyboard shortcut: ESC closes sidebar on mobile
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      const sidebar = document.querySelector('.sidebar');
      if (sidebar && sidebar.classList.contains('open')) {
        sidebar.classList.remove('open');
        document.body.classList.remove('sidebar-open');
        const overlay = document.querySelector('.mobile-overlay');
        if (overlay) {
          overlay.classList.remove('active');
          setTimeout(() => { overlay.style.display = 'none'; }, 300);
        }
      }
    }
  });
});
