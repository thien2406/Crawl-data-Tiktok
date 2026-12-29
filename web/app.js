const $ = (selector) => document.querySelector(selector);

const form = $('#download-form');
const input = $('#url');
const startButton = $('#start');
const cancelButton = $('#cancel');
const pasteButton = $('#paste');
const parallelInput = $('#parallel');

const token =
  $('meta[name="app-token"]')?.content?.trim() || '';

let starting = false;
let cancelling = false;
let refreshing = false;
let connectionError = false;
let lastStatus = '';

function showError(message = '') {
  const element = $('#form-error');
  element.textContent = message;
  element.hidden = !message;
}

async function requestJson(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    cache: 'no-store',
  });

  const text = await response.text();
  let data = null;

  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    // Server có thể trả trang HTML khi gặp lỗi.
  }

  if (!response.ok) {
    const message =
      typeof data?.error === 'string'
        ? data.error
        : `Máy chủ đang gặp lỗi (HTTP ${response.status}). Vui lòng thử lại.`;

    throw new Error(message);
  }

  if (!data || typeof data !== 'object') {
    throw new Error('Máy chủ trả về dữ liệu không hợp lệ.');
  }

  return data;
}

async function post(path, body = {}) {
  if (!token || token === '__APP_TOKEN__') {
    throw new Error(
      'Ứng dụng chưa được cấu hình token hợp lệ. Vui lòng kiểm tra máy chủ.'
    );
  }

  return requestJson(path, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-App-Token': token,
    },
    body: JSON.stringify(body),
  });
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();

  if (starting || cancelling || startButton.disabled) return;

  showError('');

  const url = input.value.trim();
  const parallel = Number(parallelInput.value);

  if (!url) {
    showError('Vui lòng nhập liên kết video hoặc trang cá nhân.');
    input.focus();
    return;
  }

  if (!Number.isInteger(parallel) || parallel < 1) {
    showError('Số lượt tải song song phải là số nguyên lớn hơn 0.');
    return;
  }

  starting = true;
  startButton.disabled = true;

  try {
    await post('/api/start', { url, parallel });
  } catch (error) {
    showError(error.message || 'Không thể bắt đầu tải.');
  } finally {
    starting = false;
    startButton.disabled = false;
    await refresh();
  }
});

cancelButton.addEventListener('click', async () => {
  if (cancelling || cancelButton.disabled) return;

  cancelling = true;
  cancelButton.disabled = true;
  showError('');

  try {
    await post('/api/cancel');
  } catch (error) {
    showError(error.message || 'Không thể dừng tác vụ.');
  } finally {
    cancelling = false;
    cancelButton.disabled = false;
    await refresh();
  }
});

pasteButton.addEventListener('click', async () => {
  try {
    input.value = await navigator.clipboard.readText();
    showError('');
  } catch {
    showError(
      'Không thể truy cập clipboard. Hãy dán liên kết bằng bàn phím.'
    );
  } finally {
    input.focus();
  }
});

async function refresh() {
  if (refreshing) return;
  refreshing = true;

  try {
    const state = await requestJson('/api/status');

    if (typeof state.status !== 'string') {
      throw new Error('Dữ liệu trạng thái không hợp lệ.');
    }

    if (connectionError) {
      showError('');
      connectionError = false;
    }

    const active =
      state.status === 'running' ||
      state.status === 'cancelling';

    startButton.disabled = active || starting || cancelling;
    input.disabled = active || starting;
    pasteButton.disabled = active || starting;
    parallelInput.disabled = active || starting;

    $('#job').hidden = state.status === 'idle';

    cancelButton.hidden = !active;
    cancelButton.disabled =
      cancelling || state.status === 'cancelling';

    $('#progress').hidden = !active;
    $('#download').hidden = state.status !== 'done';

    const logs = Array.isArray(state.logs) ? state.logs : [];
    $('#logs').textContent =
      logs.join('\n') || 'Chưa có hoạt động.';

    const titles = {
      running: 'Đang tải video…',
      cancelling: 'Đang dừng…',
      done: 'File ZIP đã sẵn sàng!',
      cancelled: 'Đã dừng tác vụ',
      error: 'Chưa thể hoàn tất',
    };

    $('#job-title').textContent =
      state.status === 'done' && state.errors
        ? 'Đã tạo ZIP, một số video bị lỗi'
        : titles[state.status] || '';

    $('#status-icon').textContent =
      state.status === 'done'
        ? '✓'
        : state.status === 'error'
          ? '!'
          : '↻';

    const description = $('#job-description');

    if (state.status === 'done') {
      description.textContent =
        `Đã đóng gói ${state.count ?? 0} video từ @${state.username ?? ''}.` +
        (state.errors
          ? ` Có ${state.errors} lỗi tải; một số video có thể bị thiếu. Xem nhật ký.`
          : ' Nhấn bên dưới để lưu về máy.');
    } else if (state.status === 'running') {
      description.textContent =
        `Đang xử lý trang @${state.username ?? ''}. ` +
        'Thời gian tùy thuộc vào số lượng video.';
    } else {
      description.textContent =
        state.message || 'Vui lòng chờ trong giây lát.';
    }

    if (
      state.status !== lastStatus &&
      state.status !== 'idle'
    ) {
      $('#job').scrollIntoView({
        behavior: 'smooth',
        block: 'nearest',
      });
    }

    lastStatus = state.status;
  } catch (error) {
    if (!starting && !cancelling) {
      connectionError = true;
      showError(
        error.message || 'Không thể kết nối ứng dụng.'
      );
    }
  } finally {
    refreshing = false;
  }
}

refresh();
setInterval(refresh, 1500);