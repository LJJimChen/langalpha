import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import TimezonePicker from '@/components/TimezonePicker';
import { Input } from '@/components/ui/input';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { useHomeTimezone } from '@/hooks/useHomeTimezone';
import { useLocale } from '@/hooks/useLocale';
import { formatTimezoneName } from '@/lib/format';
import OptionSelect from '@/pages/Automations/components/OptionSelect';
import TimeField from '@/pages/Automations/components/TimeField';
import type { FormPatch, FormState } from '@/pages/Automations/utils/form';
import { formatTimeOfDay } from '@/pages/Automations/utils/time';
import { MORNING, parseTime } from '@/pages/Automations/utils/timeOfDay';
import {
  TRADING_CALENDARS,
  TRADING_MONTHS,
  TRADING_PERIOD_LIMITS,
  TRADING_PERIODS,
  formatTradingDayReadout,
  isTradingDayPeriod,
} from './tradingDay';
import { formToTradingDayConfig } from './tradingDayForm';

const pad = (n: number) => String(n).padStart(2, '0');

/** A trading day's mark: a span with the period's last session lit. */
export function TradingDayMark() {
  return (
    <span className="automation-meter-track automations-cadence-track" aria-hidden="true">
      <span className="automation-meter-gap" style={{ left: '18%', width: '64%' }} />
      <span className="automation-meter-threshold" style={{ left: '82%' }} />
      <span className="automation-meter-dot" style={{ left: '82%' }} />
    </span>
  );
}

/** The market calendar, period, which trading day, its wall time and zone. */
export function TradingDayFields({ form, patch }: { form: FormState; patch: FormPatch }) {
  const { t } = useTranslation();
  const homeZone = useHomeTimezone();
  const limit = isTradingDayPeriod(form.td_period) ? TRADING_PERIOD_LIMITS[form.td_period] : 31;
  const time = parseTime(form.td_time) ?? MORNING;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <OptionSelect
        aria-label={t('automation:tradingCalendar')}
        value={form.td_calendar}
        options={TRADING_CALENDARS}
        onChange={(calendar) => patch('td_calendar', calendar)}
        className="w-48"
      />
      <OptionSelect
        aria-label={t('automation:tradingPeriod')}
        value={form.td_period}
        options={TRADING_PERIODS}
        onChange={(period) => patch('td_period', period)}
        className="w-36"
      />
      {form.td_period === 'month_of_year' && (
        <OptionSelect
          aria-label={t('automation:tradingMonth')}
          value={form.td_month}
          options={TRADING_MONTHS}
          onChange={(month) => patch('td_month', month)}
          className="w-32"
        />
      )}
      {form.td_period !== 'day' && (
        <>
          <SegmentedControl
            label={t('automation:tradingDirection')}
            value={form.td_direction}
            onChange={(direction) => patch('td_direction', direction)}
            options={[
              { value: 'start', label: t('automation:tradingFromStart') },
              { value: 'end', label: t('automation:tradingFromEnd') },
            ]}
          />
          <Input
            type="number"
            min={1}
            max={limit}
            step={1}
            aria-label={t('automation:tradingDayNumber')}
            value={form.td_count}
            onChange={(e) => patch('td_count', e.target.value)}
            className="w-20 font-mono tabular-nums"
          />
        </>
      )}
      <TimeField
        value={time}
        onChange={(next) => patch('td_time', `${pad(next.hour)}:${pad(next.minute)}`)}
        aria-label={t('automation:time')}
        className="w-28"
      />
      <span className="flex items-center gap-2">
        <span className="automation-form-joiner">{t('automation:inZone')}</span>
        <TimezonePicker
          value={form.timezone}
          onChange={(zone) => patch('timezone', zone)}
          home={{ zone: homeZone, label: t('timezone.yours') }}
          aria-label={t('automation:tradingTimeZone')}
          className="min-w-40 max-w-64"
        />
      </span>
    </div>
  );
}

/** What the chosen trading day adds up to, in the reader's clock and zone. */
export function TradingDayReadout({ form }: { form: FormState }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const config = useMemo(() => formToTradingDayConfig(form), [form]);
  const time = parseTime(config.time) ?? MORNING;
  return (
    <p className="automation-form-readout">
      {formatTradingDayReadout(
        config,
        t,
        formatTimeOfDay(time.hour, time.minute, locale),
        formatTimezoneName(form.timezone, locale),
      )}
    </p>
  );
}
