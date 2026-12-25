import {test,expect,type Page} from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

async function check(page:Page,scene:string) {
  await page.waitForLoadState('domcontentloaded')
  await page.waitForTimeout(450)
  const shift=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)
  expect.soft(shift,scene).toBeLessThanOrEqual(1)
  const report=await new AxeBuilder({page}).withRules(['color-contrast','empty-heading','button-name','aria-valid-attr-value','label','document-title']).analyze()
  const problems=report.violations.flatMap(v=>v.nodes.map(node=>[v.id,node.html.slice(0,180),node.failureSummary?.slice(-150)]))
  if(problems.length) console.log(scene, JSON.stringify(problems.slice(0,15)))
  expect.soft(problems.length,scene).toEqual(0)
}

for (const width of [1440,1280,1024,390])test('布局与辅助功能 '+width, async({page})=>{
  await page.setViewportSize({width,height:width===390?844:900})
  const errors:string[]=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.goto('/clinic/login')
  await page.getByText('填写新客建档').waitFor()
  await check(page,'患者入口-'+width)
  await page.getByText('填写新客建档').click()
  await expect(page.locator('dialog')).toBeVisible()
  await check(page,'建档-'+width)
  await page.getByRole('button',{name:'取消',exact:true}).click()
  await expect(page.locator('dialog')).toHaveCount(0)
  await page.goto('/staff/login')
  await page.getByRole('button',{name:'进入接诊工作台'}).click()
  await page.waitForURL('**/doctor/**')
  await check(page,'接诊-'+width)
  await page.goto('/settlement')
  await page.waitForURL('**/doctor/**')
  await page.goto('/operations')
  await page.locator('.pilot-grid').waitFor()
  await check(page,'经营-'+width)
  expect(errors).toEqual([])
})
