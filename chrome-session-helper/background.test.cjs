const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const {webcrypto} = require('node:crypto');

async function main() {
  const events = {};
  const state = {pairingCode: 'test-pairing'};
  let calls = [], cookieReads = [], expired = false;
  const event = key => ({addListener: listener => events[key] = listener});
  const chrome = {
    storage: {local: {get: async () => ({...state}), set: async values => Object.assign(state, values)}},
    cookies: {get: async query => {cookieReads.push(query); return {value: 'test-cookie', expirationDate: expired ? 1 : Date.now()/1000+3600};}, onChanged: event('cookie')},
    alarms: {create: () => {}, onAlarm: event('alarm')},
    runtime: {id: 'test-id', getURL: path => 'chrome-extension://test-id/'+path,
      onInstalled: event('installed'), onStartup: event('startup'), onMessage: event('message')}
  };
  const context = vm.createContext({chrome, crypto: webcrypto, TextEncoder, AbortSignal,
    fetch: async (url, options) => {calls.push({url, options}); return {ok: true, json: async () => ({message:'OK'})};}});
  vm.runInContext(fs.readFileSync(__dirname+'/background.js', 'utf8'), context);
  await vm.runInContext('sync()', context);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, 'http://127.0.0.1:8767/extension-connect');
  assert.equal(calls[0].options.headers.Authorization, 'Bearer test-pairing');
  assert.equal(JSON.parse(calls[0].options.body).token, 'test-cookie');
  assert.equal(cookieReads[0].url, 'https://webtopserver.smartschool.co.il/server/');
  assert.equal(cookieReads[0].name, 'webToken');
  assert.equal(JSON.stringify(state).includes('test-cookie'), false);
  await vm.runInContext('sync()', context);
  assert.equal(calls.length, 1, 'unchanged cookie is not repeatedly imported');
  events.cookie({removed:false, cookie:{name:'otherCookie', domain:'webtopserver.smartschool.co.il'}});
  events.cookie({removed:false, cookie:{name:'webToken', domain:'unrelated.example'}});
  assert.equal(calls.length, 1);
  expired = true;
  await vm.runInContext('sync(true)', context);
  assert.equal(calls.length, 1, 'expired cookie is not sent');
  const manifest = JSON.parse(fs.readFileSync(__dirname+'/manifest.json'));
  assert.deepEqual(manifest.permissions, ['cookies','storage','alarms']);
  assert.deepEqual(manifest.host_permissions, ['https://webtopserver.smartschool.co.il/*','http://127.0.0.1/*']);
  const digest = require('node:crypto').createHash('sha256').update(Buffer.from(manifest.key, 'base64')).digest('hex').slice(0,32);
  const id = [...digest].map(c => String.fromCharCode(97+parseInt(c,16))).join('');
  assert.equal(id, 'nbikapbelofbaobmdpbomjjhgdigmaed');
  console.log('Chrome helper checks passed: cookie scope, receiver, pairing, expiry, deduplication and extension identity.');
}
main().catch(error => {console.error(error);process.exitCode=1;});
