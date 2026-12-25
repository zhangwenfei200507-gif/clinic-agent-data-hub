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
  await page.goto('/staff/login')
  await page.getByRole('button',{name:'进入数据中台'}).click()
  await page.getByRole('heading',{name:'数据中台工作台'}).waitFor()
  for(const theme of ['light','dark']){
    await page.evaluate(t=>{localStorage.setItem('dental_hub_ui_theme_v1',t)},theme)
    for(const target of ['workbench','knowledge','review']){
      await page.goto('/?page='+target)
      await page.locator('main').waitFor()
      await page.waitForTimeout(750)
      await expect(page.locator('html')).toHaveAttribute('data-theme',theme)
      await check(page,theme+'-'+target+'-'+width)
    }
  }
  await page.keyboard.press('Control+k')
  await page.locator('[cmdk-input]').fill('种植')
  await expect(page.locator('[cmdk-list]')).toContainText('知识 ·')
  expect(errors).toEqual([])
})
