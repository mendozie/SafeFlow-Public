// Open the local demo, sign in, and create a transfer awaiting confirmation.
// From the repository root, run playwright-cli run-code --filename scripts/phase3/client-pending-transfer.browser.js.
async (page) => {
  const origin = new URL(page.url()).origin;
  if (!['localhost', '127.0.0.1'].includes(new URL(origin).hostname)) {
    throw new Error('Open the local synthetic bank before running this check.');
  }
  await page.goto(`${origin}/#client/history`);
  const entry = page.getByRole('button', { name: /^Операция .*Перевод, .*Нужно подтверждение,/ }).first();
  await entry.waitFor();
  const label = await entry.getAttribute('aria-label');
  const id = /^Операция ([\w-]+):/.exec(label)?.[1];
  if (!id) throw new Error('The transfer history entry has no operation ID.');
  await entry.click();
  await page.getByRole('button', { name: 'Перейти к переводу' }).click();
  await page.getByRole('heading', { name: 'Подтвердите перевод' }).waitFor({ timeout: 5000 });
  if (new URL(page.url()).hash !== `#client/transfer/${id}`) {
    throw new Error('The transfer screen must reopen the operation selected in history.');
  }
}
