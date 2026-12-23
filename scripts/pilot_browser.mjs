/* global page */
// Run through chrome-devtools-axi via pilot_smoke.py, which appends a stage call.
async function waitFor(expression, label) {
  const deadline = Date.now() + 25_000;
  while (Date.now() < deadline) {
    if (await page.eval(expression)) return;
    await page.wait(150);
  }
  throw new Error(`Timed out waiting for ${label}`);
}

const text = (selector, value) =>
  `() => [...document.querySelectorAll(${JSON.stringify(selector)})].some(el => el.innerText.trim() === ${JSON.stringify(value)})`;
const includes = (selector, value) =>
  `() => [...document.querySelectorAll(${JSON.stringify(selector)})].some(el => el.innerText.includes(${JSON.stringify(value)}))`;

async function button(label, scope = 'body') {
  const match = ` [...document.querySelectorAll(${JSON.stringify(`${scope} button`)})].find(el => !el.disabled && el.innerText.trim() === ${JSON.stringify(label)})`;
  await waitFor(`() => Boolean(${match})`, `enabled button: ${label}`);
  // Resolve text again at click time rather than keeping a potentially stale snapshot reference.
  await page.eval(`() => { const element = ${match}; if (!element) throw new Error('Button changed'); element.click(); }`);
}

async function choose(selector, value) {
  const selected = await page.eval(`() => {
    const field = document.querySelector(${JSON.stringify(selector)});
    const value = ${JSON.stringify(value)};
    if (!field || ![...field.options].some(option => option.value === value)) return false;
    field.value = value;
    field.dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  }`);
  assert(selected, 'Expected an available select option');
}

async function signIn(origin, login) {
  const result = await page.open(origin);
  if (result.status !== 200) throw new Error('Native Next page did not load');
  await waitFor(text('h1', 'Sign in to your workspace'), 'fresh sign-in screen');
  await page.fill('#live-email', login.email);
  await page.fill('#live-password', login.password);
  await page.click('.live-sign-in button[type="submit"]');
  await waitFor(text('button', 'Sign out'), 'successful sign-in');
}

async function project(name) {
  await button(name, 'nav[aria-label="Projects"]');
  await waitFor(text('h1', name), 'selected project');
}

async function ask(question) {
  await page.fill('#live-question', question);
  await button('Ask question');
  await waitFor(text('article h3', question), 'saved question receipt');
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

// eslint-disable-next-line @typescript-eslint/no-unused-vars -- pilot_smoke.py appends the call.
async function journey(stage, data) {
  const { origin, login, shared, privateDraft, unrelated, citation, passage, answerable, gap, reply,
    securityRoute, platform, infraPurpose } = data;
  switch (stage) {
    case 'alex':
      await signIn(origin, login);
      await waitFor(text('nav button', privateDraft), 'creator-only draft');
      await project(shared);
      await ask(answerable);
      await button(citation);
      await waitFor(text('blockquote mark', passage), 'exact highlighted source passage');
      await button('Close source');
      await button('Project requests');
      await waitFor(text('main p', 'No team requests for this project yet.'), 'no handoff after cited answer');
      await button('Questions');
      await ask(gap);
      await waitFor(text('article h4', 'No matching evidence'), 'document evidence gap');
      await button('Send to a team');
      await page.wait('.live-handoff textarea', 25_000);
      const route = '.live-handoff select';
      if (await page.eval(`() => Boolean(document.querySelector(${JSON.stringify(route)}))`)) {
        await choose(route, securityRoute);
      }
      await waitFor(text('.live-handoff strong', 'Security Architecture'), 'verified destination');
      await button('Send team request');
      await waitFor(text('main h2', gap), 'saved handoff');
      await waitFor(text('.live-jira-delivery .tag', 'Not mapped'), 'truthful Jira status');
      return;
    case 'jordan':
      await signIn(origin, login);
      await waitFor(text('h1', 'No projects available'), 'no originating project grant for receiver');
      await button('Team inbox');
      await waitFor(text('.live-request-row strong', gap), 'incoming request in receiver inbox');
      await page.click('.live-request-list .live-request-row');
      await button('Mark in review');
      await waitFor(text('.tag', 'In review'), 'review committed');
      await page.fill('#workflow-reply', reply);
      await button('Send reply');
      await waitFor(text('.live-reply-body', reply), 'reply committed');
      return;
    case 'alex-reload':
      await page.open(origin);
      await project(shared);
      await waitFor(text('article h3', answerable), 'cited question persisted after reload');
      await button('Open request and latest reply');
      await waitFor(text('.live-reply-body', reply), 'unapproved reply readable after reload');
      await waitFor(includes('.tag', 'Not approved'), 'separate approval state');
      return;
    case 'jordan-approve':
      await button('Approve version 1');
      await waitFor(text('.tag', 'Approved for reuse'), 'version-specific approval');
      return;
    case 'alex-platform':
      await button('Back to questions');
      await button('Infrastructure request');
      await waitFor(text('.live-intake-form .live-route strong', platform), 'opted-in Platform route');
      await page.fill('.live-intake-form textarea[name="purpose"]', infraPurpose);
      await choose('.live-intake-form select[name="network"]', 'Development isolated');
      await choose('.live-intake-form select[name="classification"]', 'internal');
      await button('Review request');
      await waitFor(text('h1', 'Review infrastructure request'), 'reviewed infrastructure details');
      await button('Edit details');
      await page.fill('.live-intake-form input[name="cpu"]', '3');
      await button('Review request');
      await waitFor(text('.live-intake-facts dd', '3'), 'edited CPU count in review');
      await button('Submit to Platform');
      await waitFor(text('h1', 'Infrastructure request sent'), 'persisted Platform receipt');
      await waitFor(includes('.live-intake-receipt p', 'Nothing has been provisioned'), 'no provisioning claim');
      return;
    case 'jordan-withdraw':
      await button('Withdraw approval');
      await waitFor(text('.tag', 'Approval withdrawn'), 'withdrawal recorded');
      return;
    case 'priya':
      await signIn(origin, login);
      await project(shared);
      assert(!await page.eval(text('nav button', privateDraft)), 'teammate can see creator-only draft');
      await waitFor(text('main p', 'Questions you ask in this project will appear here.'), 'teammate history privacy');
      await button('Project requests');
      await waitFor(text('.live-request-row strong', gap), 'teammate sees authorized request');
      return;
    case 'outsider':
      await signIn(origin, login);
      await project(unrelated);
      assert(!await page.eval(text('nav button', shared)), 'unrelated account can see Fraud project');
      await button('Team inbox');
      await button('Answered');
      await waitFor(includes('main p', 'Requests you can access will move here'), 'no unrelated answered requests');
      await button('Sign out');
      await waitFor(text('h1', 'Sign in to your workspace'), 'signed-out state');
      await page.open(origin);
      await waitFor(text('h1', 'Sign in to your workspace'), 'signed-out state survived reload');
      return;
    default:
      throw new Error('Unknown journey stage');
  }
}
