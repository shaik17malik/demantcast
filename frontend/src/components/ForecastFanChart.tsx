import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { OverviewChartPoint } from '../types/api'

interface Props {
  data: OverviewChartPoint[]
  forecastStartDate: string | null
  hasUncertainty: boolean
  unitOfMeasure: string
  height?: number
}

export function ForecastFanChart({
  data,
  forecastStartDate,
  hasUncertainty,
  unitOfMeasure,
  height = 340,
}: Props) {
  const chartData = data.map((d) => {
    const hasBand = hasUncertainty && d.p10 !== null && d.p90 !== null
    return {
      ...d,
      band_base: hasBand ? d.p10 : null,
      band_range: hasBand ? Math.max(0, (d.p90 ?? 0) - (d.p10 ?? 0)) : null,
    }
  })

  if (!chartData.length) {
    return (
      <div className="flex items-center justify-center h-64 text-sm text-slate-500 border border-dashed border-slate-200 rounded-lg">
        No historical or forecast time-series points available for this selection.
      </div>
    )
  }

  return (
    <div style={{ width: '100%', height }}>
      <ResponsiveContainer>
        <ComposedChart data={chartData} margin={{ top: 12, right: 20, left: 0, bottom: 4 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
          <XAxis
            dataKey="date"
            tick={{ fontSize: 11, fill: '#64748b' }}
            tickFormatter={(v: string) => v.slice(5)}
            minTickGap={24}
          />
          <YAxis
            tick={{ fontSize: 11, fill: '#64748b' }}
            width={52}
            tickFormatter={(v: number) => `${Math.round(v)}`}
          />
          <Tooltip
            content={({ active, payload, label }) => {
              if (!active || !payload?.length) return null
              const row = payload[0]?.payload as OverviewChartPoint
              return (
                <div className="bg-white border border-slate-200 rounded-lg shadow-lg p-3 text-xs space-y-1">
                  <div className="font-semibold text-slate-900">{label}</div>
                  {row.actual_units !== null && (
                    <div className="text-slate-700">
                      Actual Demand:{' '}
                      <span className="font-semibold tabular-nums">
                        {row.actual_units.toLocaleString()} {unitOfMeasure}
                      </span>
                    </div>
                  )}
                  {row.is_missing_actual && (
                    <div className="text-amber-700 font-medium">Actual missing (imputed in history)</div>
                  )}
                  {row.is_stockout_constrained && (
                    <div className="text-rose-700 font-medium">Stockout-constrained day</div>
                  )}
                  {row.forecast_units !== null && (
                    <div className="text-indigo-700">
                      Forecast (P50):{' '}
                      <span className="font-semibold tabular-nums">
                        {row.forecast_units.toLocaleString()} {unitOfMeasure}
                      </span>
                    </div>
                  )}
                  {hasUncertainty && row.p10 !== null && row.p90 !== null && (
                    <div className="text-slate-500 tabular-nums">
                      P10–P90 Band: {row.p10.toLocaleString()} – {row.p90.toLocaleString()} {unitOfMeasure}
                    </div>
                  )}
                </div>
              )
            }}
          />
          {forecastStartDate && (
            <ReferenceLine
              x={forecastStartDate}
              stroke="#94a3b8"
              strokeDasharray="4 4"
              label={{ value: 'Forecast Start', position: 'top', fill: '#64748b', fontSize: 11 }}
            />
          )}
          {hasUncertainty && (
            <Area
              type="monotone"
              dataKey="band_base"
              stackId="uncertainty"
              stroke="none"
              fill="transparent"
              isAnimationActive={false}
            />
          )}
          {hasUncertainty && (
            <Area
              type="monotone"
              dataKey="band_range"
              stackId="uncertainty"
              stroke="none"
              fill="#6366f1"
              fillOpacity={0.18}
              isAnimationActive={false}
            />
          )}
          <Line
            type="monotone"
            dataKey="actual_units"
            stroke="#0f172a"
            strokeWidth={2}
            dot={false}
            connectNulls={false}
            isAnimationActive={false}
          />
          <Line
            type="monotone"
            dataKey="forecast_units"
            stroke="#4f46e5"
            strokeWidth={2.5}
            strokeDasharray="5 3"
            dot={{ r: 2.5, fill: '#4f46e5' }}
            isAnimationActive={false}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  )
}
