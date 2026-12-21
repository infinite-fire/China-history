// Browser evidence collector. Run an independent scenario against the exact ZIP candidate.
import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const [ac, releaseId, url] = process.argv.slice(2);
const {HARNESS_DIGEST:digest, HARNESS_ARTIFACT:zip} = process.env;
if(!/^AC-0(0[1-9]|1[0-3])$/.test(ac) || !/^[a-z0-9_-][a-z0-9._-]{0,79}$/i.test(releaseId)
    || !/^http:\/\/127\.0\.0\.1:[0-9]+\/?$/.test(url) || !zip || !/^[0-9a-f]{64}$/.test(digest)){
  throw new Error('需要制品和摘要。用法 node qa/browser_probe.mjs AC-001 releaseId http://127.0.0.1:4173');
}
const hash = data => createHash('sha256').update(data).digest('hex');
if (hash(await fs.readFile(zip)) !== digest) throw new Error('候选包已变化');
const response = await fetch(new URL('/__qa_candidate',url),{redirect:'error'});
if(!response.ok || await response.text()!==digest) throw new Error('测试站候选包不一致');
const {run}=await import(pathToFileURL(resolve('tests/e2e',ac+'.mjs')).href);
const require=createRequire(import.meta.url);
const {chromium}=require('playwright');
const dir=resolve('.harness-runtime/qa',digest);
await fs.mkdir(dir,{recursive:true});
const browser=await chromium.launch({headless:true,...(process.env.QA_CHROME?{executablePath:process.env.QA_CHROME}:{})});
try {
  const context=await browser.newContext({viewport:{width:1440,height:900}});
  await context.tracing.start({screenshots:true,snapshots:true});
  const page=await context.newPage();
  const steps=[];
  await page.goto(url);
  await page.getByTestId('release-id').waitFor({state:'attached'});
  if ((await page.getByTestId('release-id').textContent()).trim()!==releaseId) throw new Error('页面版本不一致');
  await run({page,context,browser,steps,url,dir,digest,releaseId});
  if (!steps.length || !steps.every(s=>s.ok===true && s.observed)) throw new Error('缺少实测结果');
  const shot=ac+'.png', trace=ac+'.zip';
  await page.screenshot({path:resolve(dir,shot),fullPage:true});
  await context.tracing.stop({path:resolve(dir,trace)});
  const asset=async path=>({path,sha256:hash(await fs.readFile(resolve(dir,path)))});
  const result={kind:'playwright-browser-evidence',ac,releaseId,digest,url,steps,
    runner:{name:'playwright',version:require('playwright/package.json').version},
    screenshot:await asset(shot),trace:await asset(trace)};
  await fs.writeFile(resolve(dir,ac+'.browser.json'),JSON.stringify(result,null,2));
} finally { await browser.close(); }
