import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { useI18n } from '../../../shared/i18n'
import type { HourlyCallPoint } from '../types/api'

interface CallsTrendChartProps {
  data: HourlyCallPoint[]
}

export default function CallsTrendChart({ data }: CallsTrendChartProps) {
  const { isEn } = useI18n()
  return (
    <div className="h-[220px] w-full min-w-0">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
          <defs>
            <linearGradient id="callsGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#0D9488" stopOpacity={0.28} />
              <stop offset="95%" stopColor="#0D9488" stopOpacity={0.02} />
            </linearGradient>
            <linearGradient id="blockedGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#DC2626" stopOpacity={0.25} />
              <stop offset="95%" stopColor="#DC2626" stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
          <XAxis dataKey="hour" tick={{ fill: '#475569', fontSize: 12 }} axisLine={false} tickLine={false} />
          <YAxis allowDecimals={false} tick={{ fill: '#475569', fontSize: 12 }} axisLine={false} tickLine={false} />
          <Tooltip
            contentStyle={{
              backgroundColor: 'rgba(255,255,255,0.96)',
              borderRadius: '12px',
              border: '1px solid #CBD5E1',
              boxShadow: '0 10px 25px -5px rgba(15,23,42,0.12)',
              fontSize: '13px',
              color: '#0F172A',
            }}
            formatter={(val, name) => [
              isEn
                ? `${Array.isArray(val) ? val.join(' / ') : (val ?? 0)} calls`
                : `${Array.isArray(val) ? val.join(' / ') : (val ?? 0)} 次`,
              name === 'total_calls'
                ? isEn
                  ? 'Total Calls'
                  : '总调用'
                : isEn
                  ? 'Guardrail Blocks'
                  : '护栏拦截',
            ]}
            labelFormatter={(label) => (isEn ? `Hour ${label} (CST)` : `时段 ${label}（北京时间）`)}
          />
          <Area type="monotone" dataKey="total_calls" stroke="#0D9488" strokeWidth={2.2} fill="url(#callsGrad)" />
          <Area type="monotone" dataKey="blocked_calls" stroke="#DC2626" strokeWidth={2} fill="url(#blockedGrad)" />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  )
}
