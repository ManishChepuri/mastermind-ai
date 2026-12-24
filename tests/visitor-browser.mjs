/* global page */
// Run through chrome-devtools-axi; see docs/DEMO.md for the two-profile invocation.
const question = 'What access does our VM need to read restricted transaction data?';
const answerA = 'PROFILE-A: Security recommends the fictional private connection.';
const answerB = 'PROFILE-B: Security recommends a different fictional connection.';

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

async function until(expression, label) {
  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline) {
    if (await page.eval(expression)) return;
    await page.wait(150);
  }
  throw new Error(`Timed out waiting for ${label}`);
}

const literal = JSON.stringify;
const lastMessage = '.messages article:last-of-type';
function hasText(selector, value) {
  return `() => document.querySelector(${literal(selector)})?.innerText.includes(${literal(value)})`;
}

async function button(label, scope = 'body') {
  const match = `[...document.querySelectorAll(${literal(`${scope} button`)})].find(el => !el.disabled && (el.innerText.trim() === ${literal(label)} || el.firstChild?.textContent?.trim() === ${literal(label)}))`;
  await until(`() => Boolean(${match})`, `enabled button: ${label}`);
  await page.eval(`() => { const target = ${match}; if (!target) throw new Error('Button changed'); target.click(); }`);
}

async function role(value) {
  await page.wait('#persona');
  await page.eval(`() => {
    const select = document.querySelector('#persona');
    select.value = ${literal(value)};
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }`);
  const team = value === 'jordan' ? 'Security Architecture' : 'Fraud Engineering';
  await until(hasText('.org-switch', team), `${value} workspace`);
}

async function ask() {
  await page.fill('#question', question);
  await page.click('.composer button[type="submit"]');
  await until(`() => document.querySelector('#question')?.value === ''`, 'question saved');
}

async function inbox() {
  await page.click('button[aria-label^="Team inbox,"]');
  await until(hasText('h1', 'Team inbox'), 'team inbox');
}

async function reply(answer) {
  await role('jordan');
  await inbox();
  await page.click('.request-row');
  await button('Mark in review', '[role="dialog"]');
  await until(hasText('.request-detail-tags', 'in review'), 'request in review');
  await page.fill('#reply', answer);
  await button('Send answer', '[role="dialog"]');
  await until(hasText('.received-answer', answer), 'saved reply');
  await button('Approve for knowledge reuse', '[role="dialog"]');
  await until(hasText('.approved-note', 'Approved for reuse'), 'saved approval');
}

async function closeRequest() {
  await page.click('button[aria-label="Close dialog"]');
}

async function openDemo(origin) {
  assert((await page.open(`${origin}/demo`)).status === 200, 'Visitor URL must open without credentials');
  await page.wait('.visitor-bar');
}

async function assertNoServiceCalls(mode) {
  const resources = await page.eval(() => performance.getEntriesByType('resource').map(entry => ({
    url: entry.name,
    type: entry.initiatorType,
    local: new URL(entry.name).origin === location.origin,
  })));
  const requests = resources.filter(({ type, local }) => type === 'fetch' || type === 'xmlhttprequest'
    || (mode === 'demo' && !local)).map(({ url }) => url);
  assert(requests.length === 0, `Visitor demo must not send service requests: ${requests.join(', ')}`);
}

// eslint-disable-next-line @typescript-eslint/no-unused-vars -- the CLI invocation appends the stage call.
async function visitorJourney(stage, origin, mode) {
  assert(mode === 'demo' || mode === 'live', 'Specify the build mode: demo or live');
  if (stage === 'a-start') {
    assert((await page.open(origin)).status === 200, 'The entry must load');
    if (mode === 'live') {
      await page.wait('#live-email');
      await page.click('a[href="/demo"]');
    }
    await page.wait('#question');
    assert(await page.eval(() => location.pathname === '/demo'),
      mode === 'live' ? 'Sign-in link must open the separate route' : 'The public demo must redirect / to /demo');
    if (mode === 'live') await page.eval(() => performance.clearResourceTimings());
    await ask();
    await until(hasText('main', 'DEMO-301'), 'simulated Jira handoff');
    await reply(answerA);
    await closeRequest();
    await role('alex');
    await button('Workspace', 'nav');
    await until(hasText('main', answerA), 'original requester received the reply');
    await role('priya');
    await ask();
    await page.wait(`${lastMessage} .citation .answer-source`);
    assert(await page.eval(hasText(lastMessage, answerA)), 'Priya must receive the approved answer');
    await assertNoServiceCalls(mode);
    console.log('A: no sign-up; Alex handed off to Jordan, Jordan replied and approved, and Priya reused the answer without service requests.');
  } else if (stage === 'b-independent') {
    await openDemo(origin);
    await page.wait('#question');
    assert(await page.eval(() => document.querySelector('#persona').value === 'alex'), 'B must start as Alex');
    assert(!await page.eval(hasText('main', 'DEMO-301')), 'B must not see A’s request');
    await role('jordan');
    await inbox();
    await until(hasText('.empty-state', 'You’re all caught up'), 'fresh Jordan inbox in B');
    await role('alex');
    await button('Workspace', 'nav');
    await ask();
    await reply(answerB);
    assert(await page.eval(hasText('.jira-story', 'DEMO-301')), 'B starts its own story numbering');
    assert(!await page.eval(hasText('[role="dialog"]', answerA)), 'B’s request must not contain A’s reply');
    await button('Withdraw approval', '[role="dialog"]');
    await until(hasText('.received-answer', 'Approval withdrawn'), 'B’s withdrawal saved');
    await assertNoServiceCalls(mode);
    console.log('B: fresh workspace and empty inbox; created, replied to, and withdrew approval on its own DEMO-301.');
  } else if (stage === 'a-revisit') {
    await openDemo(origin);
    await page.wait('#question');
    assert(await page.eval(() => document.querySelector('#persona').value === 'priya'), 'A’s role survives refresh');
    await page.wait(`${lastMessage} .citation .answer-source`);
    assert(await page.eval(hasText(lastMessage, answerA)), 'A’s answer survives refresh and B’s withdrawal');
    assert(!await page.eval(hasText('main', answerB)), 'A cannot see B’s reply');
    await role('jordan');
    await inbox();
    await button('Answered', '.list-toolbar');
    await page.click('.request-row');
    await until(hasText('.approved-note', 'Approved for reuse'), 'A’s approval was not modified by B');
    await button('Withdraw approval', '[role="dialog"]');
    await until(hasText('.received-answer', 'Approval withdrawn'), 'A’s withdrawal saved');
    assert(await page.eval(hasText('.received-answer', answerA)), 'The original reply must remain');
    await closeRequest();
    await role('priya');
    await button('Workspace', 'nav');
    await ask();
    await until(hasText('main', 'DEMO-302'), 'former approved answer now routes to a new request');
    await assertNoServiceCalls(mode);
    if (mode === 'live') {
      await page.open(origin);
      await page.wait('#live-email');
    }
    console.log('A: refresh preserved Priya, the reply and approval. A’s own withdrawal kept the original reply and the next ask created DEMO-302.');
  } else {
    throw new Error(`Unknown visitor stage: ${stage}`);
  }
}
