import { Copy } from 'lucide-react'
import { FloatingModal } from '../components/FloatingModal'
import type { useWorkbenchPage } from './useWorkbenchPage'


export function WatermarkModal({state}: {state: ReturnType<typeof useWorkbenchPage>}) {
  const {
    handleCopy, watermarkDetail, setWatermarkDetail
  } = state
  return <>
      <FloatingModal
        open={Boolean(watermarkDetail)}
        onClose={() => setWatermarkDetail(null)}
        title={`水位线原值详情 · ${watermarkDetail?.key || ''}`}
        maxWidthClass="max-w-[600px]"
        footer={
          <div className="flex justify-end gap-2">
            {watermarkDetail && (
              <button
                type="button"
                onClick={() => void handleCopy(watermarkDetail.raw, '水位线原值')}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-4 py-2 text-[13px] font-semibold text-white hover:bg-[#0F766E] cursor-pointer"
              >
                <Copy className="h-4 w-4" />
                <span>复制原值</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setWatermarkDetail(null)}
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-[13px] font-semibold text-slate-700 cursor-pointer"
            >
              关闭
            </button>
          </div>
        }
      >
        <pre className="overflow-x-auto rounded-xl bg-slate-900 p-4 text-[12px] text-slate-100 font-mono whitespace-pre-wrap break-all leading-relaxed">
          {watermarkDetail?.raw}
        </pre>
      </FloatingModal>
  </>
}
