import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const SHOTS = path.resolve(process.cwd(), '..', 'docs', 'verification', 'screenshots')

test.describe('任务 2：临床事实保护、切患者防串改与同步状态分离', () => {
  test('两名患者切换且旧建议迟到不串改表单、刷新恢复、出片与中台同步待完成分离显示', async ({ page }) => {
    fs.mkdirSync(SHOTS, { recursive: true })
    const pageErrors: string[] = []
    page.on('pageerror', (e) => pageErrors.push(e.message))

    // 使用路由拦截构造可控的竞态与同步失败场景（仅影响浏览器侧该用例，不改写业务库）
    const encA = '11111111-1111-4111-8111-111111111111'
    const encB = '22222222-2222-4222-8222-222222222222'
    const visitA = {
      encounter_id: encA,
      status: 'ACTIVE',
      intake: '36号牙尚未拔除，下周再拔除48号牙',
      patient_ref: '合成测试患者甲',
      created_at: '2026-12-21T08:00:00Z',
      orders: [],
      events: [],
      order_images: [],
    }
    const visitB = {
      encounter_id: encB,
      status: 'ACTIVE',
      intake: '36号牙未见龋坏，36号牙已充填',
      patient_ref: '合成测试患者乙',
      created_at: '2026-12-21T08:05:00Z',
      orders: [],
      events: [],
      order_images: [],
    }

    let releaseDelayedBriefA!: () => void
    const delayedBriefAGate = new Promise<void>((resolve) => {
      releaseDelayedBriefA = resolve
    })
    let briefACount = 0

    // 先完成真实医生登录拿到会话，再为本用例挂接可控竞态与同步失败路由拦截
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/staff/login')
    await page.getByRole('button', { name: '进入接诊工作台' }).click()
    await page.waitForURL('**/doctor/**')

    await page.route('**/api/doctor/workspace', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify([
          { key: 'pat-a', label: '合成测试患者甲', threads: [], visits: [visitA] },
          { key: 'pat-b', label: '合成测试患者乙', threads: [], visits: [visitB] },
        ]),
      }),
    )

    await page.route('**/api/doctor/encounters', (route) => {
      if (route.request().method() === 'GET') {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify([visitA, visitB]),
        })
      }
      return route.continue()
    })

    await page.route(`**/api/doctor/encounters/${encA}`, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(visitA) }),
    )
    await page.route(`**/api/doctor/encounters/${encB}`, (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(visitB) }),
    )

    await page.route(`**/api/doctor/encounters/${encA}/clinical-brief`, async (route) => {
      briefACount += 1
      if (briefACount === 1) {
        await delayedBriefAGate
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          encounter_id: encA,
          patient_name: '合成测试患者甲',
          allergies: [],
          clinical_alerts: [],
          complaints_summary: '36号牙尚未拔除，下周再拔除48号牙',
          detected_findings: [],
          plan_items: [
            { fdi: '48', condition: 'MISSING', condition_label: '缺牙（空槽）', note: '下周再拔除48号牙', source_badge: '治疗计划' },
          ],
          no_tooth_notice: '暂未识别到明确牙位',
          has_existing_3d: false,
          suggested_note: {
            room: '牙椅01', allergies: '', medications: '', handoff: '',
            tooth: '', finding: '暂未识别到明确牙位', periodontal: '', note_text: '患者甲初诊', patient_summary: '',
          },
          suggested_order: {
            modality: 'PANORAMIC', region: '全口上下颌曲面断层全景评估', priority: 'NORMAL', clinical_question: '患者甲全景评估',
          },
        }),
      })
    })

    await page.route(`**/api/doctor/encounters/${encB}/clinical-brief`, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          encounter_id: encB,
          patient_name: '合成测试患者乙',
          allergies: [],
          clinical_alerts: [],
          complaints_summary: '36号牙未见龋坏，36号牙已充填',
          detected_findings: [
            { fdi: '36', condition: 'FILLING', condition_label: '补牙充填', note: '36号牙已充填', source: 'DOCTOR_NOTE', source_badge: '已确认' },
          ],
          plan_items: [],
          no_tooth_notice: '',
          has_existing_3d: false,
          suggested_note: {
            room: '牙椅01', allergies: '', medications: '', handoff: '',
            tooth: '36', finding: '36号牙已充填', periodontal: '', note_text: '患者乙初诊病历', patient_summary: '',
          },
          suggested_order: {
            modality: 'PANORAMIC', region: '全口上下颌（重点关注 36(已确认：补牙充填)）', priority: 'NORMAL', clinical_question: '复查患者乙36充填状态',
          },
        }),
      }),
    )

    await page.route('**/api/doctor/encounters/*/dental-twin', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ dental_twin: null }) }),
    )
    await page.route('**/api/doctor/inbox**', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([]) }),
    )

    // 模拟已出片但中台同步失败的返回
    await page.route(`**/api/doctor/encounters/${encB}/imaging-orders`, (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          order_id: 'ord-sync-fail',
          task_id: 'task-sync-fail',
          status: 'COMPLETED',
          xray_asset: {
            asset_id: 'asset-sync-fail',
            modality: 'PANORAMIC',
            region: '全口上下颌',
            description: '本地模拟二维 X 光片已生成',
            file_url: '/api/imaging/items/asset-sync-fail/file',
          },
          auto_cleaned_3d: {
            ok: false,
            error: '中台网关连接超时',
            snapshot: null,
            cleaning_report: null,
          },
        }),
      }),
    )

    await page.goto('/doctor/encounters')
    await page.locator('aside button').filter({ hasText: '合成测试患者甲' }).first().waitFor({ timeout: 10000 })

    // 切换到「检查」页签（此时患者甲的 clinical-brief 仍在挂起中）
    const examTab = page.getByRole('tab', { name: '检查' }).or(page.getByRole('button', { name: '检查' })).first()
    await examTab.click()

    // 立即切换到患者乙
    await page.locator('aside button').filter({ hasText: '合成测试患者乙' }).first().click()
    await page.getByText('#36 补牙充填').first().waitFor({ timeout: 8000 })
    await expect(page.getByText('· 已确认').first()).toBeVisible()

    // 手动输入当前患者乙表单内容，再放行患者甲迟到的旧响应
    const regionInput = page.locator('input[name="region"]')
    const questionInput = page.locator('textarea[name="question"]')
    await regionInput.fill('患者乙手填区域-36')
    await questionInput.fill('患者乙手填检查目的')

    releaseDelayedBriefA()
    await page.waitForTimeout(500)

    // 断言患者甲迟到响应绝不改写患者乙的表单与建议
    await expect(regionInput).toHaveValue('患者乙手填区域-36')
    await expect(questionInput).toHaveValue('患者乙手填检查目的')
    await expect(page.getByText('根据「合成测试患者乙」真实主诉与病历定制检查要求').first()).toBeVisible()
    await expect(page.getByText('根据「合成测试患者甲」真实主诉与病历定制检查要求')).toHaveCount(0)

    // 签发检查单，验证“已出片”与“中台同步待完成”清晰分离显示
    await page.getByRole('button', { name: /签发检查单并生成影像/ }).click()
    await expect(page.getByText('已出片', { exact: true }).first()).toBeVisible()
    await expect(page.getByText('中台同步待完成', { exact: true }).first()).toBeVisible()
    await page.screenshot({ path: path.join(SHOTS, 'clinic-task2-sync-pending.png'), fullPage: false })

    // 切回患者甲，验证无明确牙位提示与“治疗计划（非现症）”徽章
    await page.locator('aside button').filter({ hasText: '合成测试患者甲' }).first().click()
    await expect(page.getByText(/暂未识别到明确牙位/).first()).toBeVisible()
    await expect(page.getByText(/治疗计划（非现症）/).first()).toBeVisible()
    await expect(page.getByText('#48 下周再拔除48号牙 · 治疗计划').first()).toBeVisible()
    await page.screenshot({ path: path.join(SHOTS, 'clinic-task2-plan-and-empty-tooth.png'), fullPage: false })

    // 刷新页面后队列与工作台正常恢复
    await page.reload()
    await page.locator('aside button').filter({ hasText: '合成测试患者甲' }).first().waitFor({ timeout: 10000 })
    expect(pageErrors).toEqual([])
  })

  test('患者端边界：仅读取本人已授权记录且他人的就诊记录返回拒绝', async ({ browser }) => {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } })
    const page = await ctx.newPage()
    await page.goto('/clinic/login')
    await page.getByText('填写新客建档').waitFor()

    const enterBtn = page.getByRole('button', { name: /进入|登录|查看/ }).first()
    if (await enterBtn.isVisible()) {
      await enterBtn.click()
      await page.waitForTimeout(800)
    }

    // 尝试请求一个不属于当前患者的随机就诊 ID 与医生接口，确认后端直接拒绝（不依赖前端隐藏）
    const crossResp = await page.request.get('/api/clinic/encounters/00000000-0000-4000-8000-000000009999')
    expect([401, 403, 404, 405]).toContain(crossResp.status())

    const doctorResp = await page.request.get('/api/doctor/encounters')
    expect([401, 403]).toContain(doctorResp.status())

    await ctx.close()
  })
})
