import { Copy } from 'lucide-react'
import { useI18n } from '../../../shared/i18n'
import { FloatingModal } from '../components/FloatingModal'
import type { useWorkbenchPage } from './useWorkbenchPage'

export function WatermarkModal({ state }: { state: ReturnType<typeof useWorkbenchPage> }) {
  const { bi } = useI18n()
  const { handleCopy, watermarkDetail, setWatermarkDetail } = state
  return (
    <>
      <FloatingModal
        open={Boolean(watermarkDetail)}
        onClose={() => setWatermarkDetail(null)}
        title={bi(`水位线原值详情 · ${watermarkDetail?.key || ''}`, `Watermark Raw Value · ${watermarkDetail?.key || ''}`)}
        maxWidthClass="max-w-[600px]"
        footer={
          <div className="flex justify-end gap-2">
            {watermarkDetail && (
              <button
                type="button"
                onClick={() => void handleCopy(watermarkDetail.raw, bi('水位线原值', 'Watermark Raw Value'))}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-4 py-2 text-[13px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
              >
                <Copy className="h-4 w-4" />
                <span>{bi('复制原值', 'Copy Raw Value')}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setWatermarkDetail(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-[13px] font-semibold text-slate-700 cursor-pointer"
            >
              {bi('关闭', 'Close')}
            </button>
          </div>
        }
      >
        <pre className="overflow-x-auto rounded-xl bg-slate-900 p-4 text-[12px] text-slate-100 font-mono whitespace-pre-wrap break-all leading-relaxed">
          {watermarkDetail?.raw}
        </pre>
      </FloatingModal>
    </>
  )
}
