// Run on a local production preview using playwright-cli run-code --filename.
// Only the read-only session endpoint is replaced in these startup scenarios.
async (page) => {
  const origin = new URL(page.url()).origin;
  if (!['localhost', '127.0.0.1'].includes(new URL(origin).hostname)) throw Error('Open the local preview.');
  let status = 503;
  let reads = 0;
  let stallNextRead = false;
  await page.addInitScript(() => {
    Object.defineProperty(AbortSignal, 'timeout', {value:undefined, configurable:true});
    Object.defineProperty(AbortSignal, 'any', {value:undefined, configurable:true});
  });
  let releaseFirstRead;
  const firstRead = new Promise(resolve => { releaseFirstRead = resolve; });
  const route = async intercepted => {
    if (intercepted.request().method() !== 'GET') throw Error('Unexpected session mutation');
    reads++;
    await firstRead;
    if (stallNextRead) {
      stallNextRead = false;
      return;
    }
    await intercepted.fulfill({status, json: status === 200 ? {authenticated:false, user:null} : {}});
  };
  await page.route('**/api/session/', route);
  await page.clock.install();
  const start = () => page.goto(origin + '/?session-startup=' + reads);
  const retry = page.getByRole('button', {name:'Повторить', exact:true});
  const login = page.getByRole('button', {name:'Войти в SafeFlow'});
  try {
    await start();
    await page.getByText('Подключаемся к банку…', {exact:true}).waitFor();
    releaseFirstRead();
    await retry.waitFor({timeout:4000});
    await page.getByText('Подключение к банку', {exact:true}).waitFor();
    if (/статус операции/i.test(await page.locator('main').innerText())) throw Error('A session read was presented as an uncertain payment');
    status = 200;
    await page.clock.runFor(2500);
    await login.waitFor({timeout:3000});
    if (reads !== 2) throw Error('The initially unavailable session must recover automatically');

    status = 503;
    reads = 0;
    await start();
    await retry.waitFor();
    // Restart while the automatic timer is pending. The old timer must be cancelled.
    status = 200;
    await retry.click();
    await login.waitFor();
    await page.clock.runFor(3000);
    if (reads !== 2) throw Error('Manual recovery left a stale startup timer');

    status = 503;
    reads = 0;
    await page.reload();
    await retry.waitFor();
    for (let i=0; i<3; i++) {
      const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/session/', {timeout:3000});
      await page.clock.runFor(4200);
      await (await response).finished();
    }
    await page.getByText('Проверьте, запущен ли API SafeFlow, и повторите подключение.').waitFor();
    const exhausted = reads;
    await page.clock.runFor(20000);
    if (exhausted !== 4 || reads !== exhausted) throw Error('Startup retries must stop after four reads: ' + exhausted + '/' + reads);

    status = 403;
    reads = 0;
    await page.reload();
    await retry.waitFor();
    await page.clock.runFor(20000);
    if (reads !== 1) throw Error('An authorization failure must not retry automatically');
    status = 200;
    await retry.click();
    await login.waitFor();

    reads = 0;
    stallNextRead = true;
    const aborted = page.waitForEvent('requestfailed', {
      predicate:r => new URL(r.url()).pathname === '/api/session/', timeout:10000
    });
    await page.reload();
    await page.getByText('Подключаемся к банку…', {exact:true}).waitFor();
    await page.clock.runFor(8100);
    await aborted;
    if (reads !== 1) throw Error('A retry overlapped the stalled request');
    await retry.waitFor();
    await page.clock.runFor(1100);
    await login.waitFor();
    if (reads !== 2) throw Error('The retry after a timeout must recover once');
    return {automaticRecovery:true, manualRecovery:true, exhausted, authorizationFailureReads:1, timeoutRecovered:true};
  } finally {
    releaseFirstRead();
    await page.unroute('**/api/session/', route);
  }
}
