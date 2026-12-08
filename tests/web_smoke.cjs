const assert = require("node:assert/strict");
const fs=require('node:fs');
fs.mkdirSync('test-screenshots',{recursive:true});
const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1440,height:900}});
    const errors=[]; page.on('pageerror', e=>errors.push(e.message));
    await page.goto('http://127.0.0.1:8080/');
    await page.getByText('Latest fixture',{exact:true}).waitFor();
    assert.equal(await page.locator('#region').inputValue(),'TR');
    await page.screenshot({path:'test-screenshots/overview.png',fullPage:true});
    await page.getByRole('button',{name:'Table view'}).click();
    await page.getByText('Latest fixture',{exact:true}).waitFor();
    await page.locator('#search').fill('nonexistent');
    await page.getByText('No matching records.',{exact:true}).waitFor();
    await page.locator('#search').fill('');
    await page.getByText('Latest fixture',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Snapshot archive',exact:true}).click();
    await page.getByText('Latest fixture',{exact:true}).waitFor();
    await page.locator('#archive-list [role=button]').nth(1).click();
    await page.getByText('Older fixture',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Overview',exact:true}).click();
    await page.getByText('Latest fixture',{exact:true}).waitFor();
    await page.locator('#source').selectOption('google_trends');
    await page.getByText('Fixture search',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Live discovery',exact:true}).click();
    await page.getByText('Showing saved data, not a new provider request.',{exact:true}).waitFor();
    await page.locator('#token').fill('wrong-token');
    await page.getByRole('button',{name:'Fetch live & save',exact:true}).click();
    await page.getByText('Live request failed: Invalid refresh token',{exact:true}).waitFor();
    await page.getByRole('button',{name:'Collection runs',exact:true}).click();
    await page.getByRole('heading',{name:'Collection history'}).waitFor();
    await page.locator('tbody tr').first().waitFor();
    assert.equal(await page.locator('tbody tr').count(),3);
    // WORKER_TESTS
    await page.setViewportSize({width:390,height:844});
    await page.getByRole('button',{name:'Open menu'}).click();
    await page.getByRole('button',{name:'Overview',exact:true}).click();
    await page.getByText('Fixture search',{exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
    await page.screenshot({path:'test-screenshots/mobile.png',fullPage:true});
    assert.deepEqual(errors,[]);
    console.log('React browser smoke passed');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
