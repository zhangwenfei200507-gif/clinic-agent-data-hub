import {test,expect} from '@playwright/test'
test('医生轮询保留草稿，远端变更要求核对，换人后清空',async({page})=>{
  await page.goto('/staff/login')
  await page.evaluate(async()=>{(await import('/checks/mount.tsx')).mount()})

  const input=page.getByRole('textbox',{name:'临床标注备注'})
  await input.fill('尚未保存的患者说明')
  await page.evaluate(()=>window.draw('demo1','v1'))
  await expect(input).toHaveValue('尚未保存的患者说明')
  await page.evaluate(()=>window.draw('demo1','v2'))
  await expect(page.getByText(/牙位档案已有更新/)).toBeVisible()
  await expect(input).toHaveValue('尚未保存的患者说明')
  await page.evaluate(()=>window.draw('demo2','v1'))
  await expect(input).toHaveValue('')
})
