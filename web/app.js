const $ = (selector) => document.querySelector(selector);
const token = $('meta[name="app-token"]').content;
const form = $('#download-form');
const input = $('#url');
let starting = false;
let lastStatus = '';

async function post(path, body = {}) {
  const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-App-Token': token }, body: JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Đã xảy ra lỗi. Vui lòng thử lại.');
  return data;
}
function showError(message) { const element = $('#form-error'); element.textContent = message; element.hidden = !message; }
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  showError('');
  starting = true;
  $('#start').disabled = true;
  try { await post('/api/start', { url: input.value.trim(), parallel: Number($('#parallel').value) }); await refresh(); }
  catch (error) { showError(error.message); }
  finally { starting = false; await refresh(); }
});
$('#cancel').addEventListener('click', async () => {
  $('#cancel').disabled = true;
  try { await post('/api/cancel'); await refresh(); }
  catch (error) { showError(error.message); }
});
$('#paste').addEventListener('click', async () => {
  try { input.value = await navigator.clipboard.readText(); input.focus(); }
  catch { input.focus(); showError('Không thể truy cập clipboard. Hãy dán liên kết bằng bàn phím.'); }
});
async function refresh() {
  try {
    const response = await fetch('/api/status', { cache: 'no-store' });
    if (!response.ok) throw new Error();
    const state = await response.json();
    const active = state.status === 'running' || state.status === 'cancelling';
    $('#start').disabled = active || starting;
    input.disabled = active;
    $('#paste').disabled = active;
    $('#parallel').disabled = active;
    $('#job').hidden = state.status === 'idle';
    $('#cancel').hidden = !active;
    $('#cancel').disabled = state.status === 'cancelling';
    $('#progress').hidden = !active;
    $('#download').hidden = state.status !== 'done';
    $('#logs').textContent = state.logs.join('\n') || 'Chưa có hoạt động.';
    const titles = {running: 'Đang tải video…', cancelling: 'Đang dừng…', done: 'File ZIP đã sẵn sàng!', cancelled: 'Đã dừng tác vụ', error: 'Chưa thể hoàn tất'};
    $('#job-title').textContent = state.status === 'done' && state.errors ? 'Đã tạo ZIP, một số video bị lỗi' : (titles[state.status] || '');
    $('#status-icon').textContent = state.status === 'done' ? '✓' : state.status === 'error' ? '!' : '↻';
    if (state.status === 'done') {
      $('#job-description').textContent = `Đã đóng gói ${state.count} video từ @${state.username}.` + (state.errors ? ` Có ${state.errors} lỗi tải; một số video có thể bị thiếu. Xem nhật ký.` : ' Nhấn bên dưới để lưu về máy.');
    } else if (state.status === 'running') {
      $('#job-description').textContent = `Đang xử lý trang @${state.username}. Thời gian tùy thuộc vào số lượng video.`;
    } else { $('#job-description').textContent = state.message || 'Vui lòng chờ trong giây lát.'; }
    if (state.status !== lastStatus && state.status !== 'idle') $('#job').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    lastStatus = state.status;
  } catch { if (!starting) showError('Không thể kết nối ứng dụng. Hãy kiểm tra cửa sổ chạy ứng dụng.'); }
}
refresh();
setInterval(refresh, 1500);
