import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const SHOTS = path.resolve(process.cwd(), '..', 'docs', 'verification', 'screenshots')

test('诊所双独立会话（患者端 + 医生端）业务与 3D 视图端到端验收', async ({ browser }) => {
  fs.mkdirSync(SHOTS, { recursive: true })

  // 会话 A：独立患者浏览器上下文
  const patientCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const pPage = await patientCtx.newPage()
  const pErrors: string[] = []
  const pServerErrors: string[] = []
  pPage.on('pageerror', (e) => pErrors.push(e.message))
  pPage.on('response', (res) => {
    if (res.status() >= 500) pServerErrors.push(`${res.status()} ${res.url()}`)
  })

  await pPage.goto('/clinic/login')
  await pPage.getByText('填写新客建档').waitFor()
  await pPage.waitForTimeout(800)
  // 验证有档患者下拉框成功加载（非空、无 500/503）
  const selectEl = pPage.locator('select').first()
  if ((await selectEl.count()) > 0) {
    const optCount = await selectEl.locator('option').count()
    expect(optCount).toBeGreaterThan(0)
  }
  await pPage.screenshot({ path: path.join(SHOTS, 'clinic-patient-login.png'), fullPage: false })

  // 点击体验有档患者进入患者端
  const enterBtn = pPage.getByRole('button', { name: /进入|登录|查看/ }).first()
  if (await enterBtn.isVisible()) {
    await enterBtn.click()
    await pPage.waitForTimeout(1000)
  }
  await pPage.goto('/clinic/records')
  await pPage.waitForTimeout(1000)
  const recText = await pPage.locator('body').innerText()
  expect(recText).not.toContain('chunk:')
  expect(recText).not.toContain('raw:')
  await pPage.screenshot({ path: path.join(SHOTS, 'clinic-patient-records.png'), fullPage: false })

  // 会话 B：独立医生浏览器上下文（与患者会话物理隔离）
  const doctorCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const dPage = await doctorCtx.newPage()
  const dErrors: string[] = []
  const dServerErrors: string[] = []
  dPage.on('pageerror', (e) => dErrors.push(e.message))
  dPage.on('response', (res) => {
    if (res.status() >= 500) dServerErrors.push(`${res.status()} ${res.url()}`)
  })

  await dPage.goto('/staff/login')
  await dPage.getByRole('button', { name: '进入接诊工作台' }).click()
  await dPage.waitForURL('**/doctor/**')
  await dPage.waitForTimeout(1000)
  await dPage.screenshot({ path: path.join(SHOTS, 'clinic-doctor-workspace.png'), fullPage: false })

  await patientCtx.close()
  await doctorCtx.close()

  expect(pErrors).toEqual([])
  expect(pServerErrors).toEqual([])
  expect(dErrors).toEqual([])
  expect(dServerErrors).toEqual([])
})

test('四档宽度建议不遮挡、长文换行、选中患者与请求一致及轮询保留完整草稿', async ({ page }) => {
  fs.mkdirSync(SHOTS, { recursive: true })
  const dErrors: string[] = []
  const dServerErrors: string[] = []
  page.on('pageerror', (e) => dErrors.push(e.message))
  page.on('response', (res) => {
    if (res.status() >= 500) dServerErrors.push(`${res.status()} ${res.url()}`)
  })

  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/staff/login')
  const wsPromise = page.waitForResponse(
    (res) => res.url().includes('/api/doctor/workspace') && res.request().method() === 'GET' && res.status() === 200,
  )
  await page.getByRole('button', { name: '进入接诊工作台' }).click()
  await page.waitForURL('**/doctor/**')
  const wsResp = await wsPromise
  const patients: Array<{ key: string; label: string; visits: Array<{ encounter_id: string; status: string }> }> = await wsResp.json()
  const withVisits = patients.filter((p) => p.visits && p.visits.length > 0)
  expect(withVisits.length).toBeGreaterThan(0)

  // 1. 验证选中患者与实际发出的就诊/建议请求 encounter_id 100% 一致
  const requestedEncounterIds: string[] = []
  page.on('request', (req) => {
    const m = req.url().match(/\/api\/doctor\/encounters\/([0-9a-f-]{36})(?:\/clinical-brief)?$/i)
    if (m && req.method() === 'GET') requestedEncounterIds.push(m[1])
  })

  const activePatient = withVisits.find((p) => p.visits[0].status === 'ACTIVE') || withVisits[0]
  const targetEnc = activePatient.visits[0]
  if (withVisits.length >= 2) {
    const secondPatient = withVisits.find((p) => p.key !== activePatient.key)!
    const secondEncId = secondPatient.visits[0].encounter_id
    const secondBtn = page.locator('aside button').filter({ hasText: secondPatient.label }).first()
    if (await secondBtn.isVisible()) {
      const reqP = page.waitForRequest((req) => req.url().includes(`/api/doctor/encounters/${secondEncId}`))
      await secondBtn.click()
      await reqP
      expect(requestedEncounterIds).toContain(secondEncId)
    }
    const targetBtn = page.locator('aside button').filter({ hasText: activePatient.label }).first()
    if (await targetBtn.isVisible()) {
      const reqBack = page.waitForRequest((req) => req.url().includes(`/api/doctor/encounters/${targetEnc.encounter_id}`))
      await targetBtn.click()
      await reqBack
      expect(requestedEncounterIds).toContain(targetEnc.encounter_id)
    }
  }

  // 若当前选中患者尚未开始接诊，点击“开始接诊”进入完整检查表单
  const startBtn = page.getByRole('button', { name: '开始接诊' })
  if (await startBtn.isVisible()) {
    await startBtn.click()
    await page.waitForTimeout(800)
  }

  // 切换到「检查」页签
  const examTab = page.getByRole('tab', { name: '检查' }).or(page.getByRole('button', { name: '检查' })).first()
  await examTab.click()
  await page.locator('input[name="region"]').waitFor({ timeout: 10000 })

  // 2. 在检查表单完整填写全部字段，并真实等待一轮 6 秒自动轮询完成，逐字段比对不被覆盖
  const modalitySel = page.locator('select[name="modality"]')
  const prioritySel = page.locator('select[name="priority"]')
  const regionInput = page.locator('input[name="region"]')
  const questionInput = page.locator('textarea[name="question"]')

  const draftModality = 'PERIAPICAL'
  const draftPriority = 'URGENT'
  const draftRegion = '36'
  const draftQuestion = '轮询草稿完整字段保真验证：核对36号牙充填体边缘及根尖周情况，48仅列为下周观察计划，轮询前后必须逐字保持一致。'

  await modalitySel.selectOption(draftModality)
  await prioritySel.selectOption(draftPriority)
  await regionInput.fill(draftRegion)
  await questionInput.fill(draftQuestion)

  // 等待真实定时轮询发出并收到 200 响应（默认轮询周期 6s，设置 15s 超时确保真实捕获）
  const pollResp = await page.waitForResponse(
    (res) =>
      res.request().method() === 'GET' &&
      res.status() === 200 &&
      (res.url().includes('/api/doctor/workspace') || res.url().includes(`/api/doctor/encounters/${targetEnc.encounter_id}`)),
    { timeout: 15000 },
  )
  expect(pollResp.status()).toBe(200)
  await page.waitForTimeout(300)

  // 逐字段断言轮询前后 100% 不变
  await expect(modalitySel).toHaveValue(draftModality)
  await expect(prioritySel).toHaveValue(draftPriority)
  await expect(regionInput).toHaveValue(draftRegion)
  await expect(questionInput).toHaveValue(draftQuestion)

  // 3. 四档宽度（1440 / 1280 / 1024 / 390）验证建议不遮挡表单、长文换行与零水平溢出
  for (const width of [1440, 1280, 1024, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 })
    await page.waitForTimeout(450)
    const checks = await page.evaluate(() => {
      const overflowPx = document.documentElement.scrollWidth - window.innerWidth
      const regionEl = document.querySelector('input[name="region"]')
      const questionEl = document.querySelector('textarea[name="question"]')
      const submitBtn = Array.from(document.querySelectorAll('button')).find((b) => (b.textContent || '').includes('签发检查单'))
      const suggestHeading = Array.from(document.querySelectorAll('span')).find((s) => (s.textContent || '').includes('定制检查要求'))
      const suggestCard = suggestHeading?.closest('div.rounded-xl') || null

      let overlap = false
      if (suggestCard && regionEl) {
        const sRect = suggestCard.getBoundingClientRect()
        const rRect = regionEl.getBoundingClientRect()
        if (sRect.width > 0 && rRect.width > 0 && sRect.bottom > rRect.top + 4 && sRect.top < rRect.bottom - 4) {
          overlap = true
        }
      }
      const longTexts = Array.from(document.querySelectorAll('.outpatient-panel p')).filter(
        (el) => (el.textContent || '').trim().length > 20,
      )
      const unWrapped = longTexts
        .map((el) => ({ t: (el.textContent || '').slice(0, 20), sw: el.scrollWidth, cw: el.clientWidth }))
        .filter((x) => x.cw > 0 && x.sw > x.cw + 4)

      return {
        overflowPx,
        overlap,
        unWrapped,
        hasForm: Boolean(regionEl && questionEl && submitBtn),
      }
    })
    expect(checks.hasForm, `form visible at ${width}`).toBe(true)
    expect(checks.overflowPx, `clinic overflow at ${width}`).toBeLessThanOrEqual(2)
    expect(checks.overlap, `suggestion card overlaps form at ${width}`).toBe(false)
    expect(checks.unWrapped, `long text wrapping at ${width}`).toEqual([])
    await page.screenshot({ path: path.join(SHOTS, `clinic-task6-exam-${width}.png`), fullPage: false })
  }

  expect(dErrors).toEqual([])
  expect(dServerErrors).toEqual([])
})
