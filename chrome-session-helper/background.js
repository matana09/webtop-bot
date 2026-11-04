const SCHOOL = 'https://webtopserver.smartschool.co.il/server/';
const RECEIVER = 'http://127.0.0.1:8767/extension-connect';
let busy = false;

async function status(message) {
  await chrome.storage.local.set({status: message});
}

async function sync(force = false) {
  if (busy) return {message: 'A session check is already running.'};
  busy = true;
  try {
    const state = await chrome.storage.local.get(['pairingCode', 'lastHash']);
    if (!state.pairingCode) return {message: 'Pair this helper with the local page first.'};
    const cookie = await chrome.cookies.get({url: SCHOOL, name: 'webToken'});
    if (!cookie?.value || (cookie.expirationDate && cookie.expirationDate <= Date.now() / 1000)) {
      const message = 'No current WEBTOP session. Sign in to WEBTOP normally on this Chrome profile.';
      await status(message);
      return {message};
    }
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(cookie.value));
    const hash = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
    if (!force && hash === state.lastHash) return {message: 'This session has already been transferred.'};
    const response = await fetch(RECEIVER, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + state.pairingCode},
      body: JSON.stringify({token: cookie.value}),
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(90000)
    });
    const result = await response.json();
    if (response.ok) {
      await chrome.storage.local.set({lastHash: hash});
    }
    await status(result.message);
    return {message: result.message};
  } catch {
    const message = 'The local bot is unavailable. The helper will retry automatically.';
    await status(message);
    return {message};
  } finally {
    busy = false;
  }
}

function arm() {
  chrome.alarms.create('webtop-session-sync', {periodInMinutes: 5});
}
chrome.runtime.onInstalled.addListener(() => {arm(); void sync();});
chrome.runtime.onStartup.addListener(() => {arm(); void sync();});
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === 'webtop-session-sync') void sync();
});
chrome.cookies.onChanged.addListener(change => {
  const domain = change.cookie.domain.replace(/^\./, '');
  if (!change.removed && change.cookie.name === 'webToken' &&
      (domain === 'webtopserver.smartschool.co.il' || domain === 'smartschool.co.il')) void sync();
});
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !sender.url?.startsWith(chrome.runtime.getURL(''))) return;
  if (message.action === 'pair') {
    if (!/^[A-Za-z0-9_-]{40,60}$/.test(message.code || '')) {
      reply({message: 'Copy the full pairing code from the local page.'});
      return;
    }
    chrome.storage.local.set({pairingCode: message.code, lastHash: ''}).then(() => sync(true)).then(reply);
    return true;
  }
  if (message.action === 'sync') {
    sync(true).then(reply);
    return true;
  }
});
