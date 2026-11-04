const statusNode = document.getElementById('status');
chrome.storage.local.get('status').then(state => {statusNode.textContent = state.status || 'Not paired yet.';});
async function send(message) {
  statusNode.textContent = 'Checking session…';
  try {
    const result = await chrome.runtime.sendMessage(message);
    statusNode.textContent = result?.message || 'Open the helper again to see its status.';
  } catch {
    statusNode.textContent = 'Open the helper again to see its status.';
  }
}
document.getElementById('pair').addEventListener('click', () => {
  const code = document.getElementById('code').value.trim();
  document.getElementById('code').value = '';
  void send({action: 'pair', code});
});
document.getElementById('sync').addEventListener('click', () => {void send({action: 'sync'});});
