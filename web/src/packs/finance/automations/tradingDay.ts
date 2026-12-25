import type { TFunction } from 'i18next';
import type { TriggerKindEntry } from '@/packs/slots/automationTriggers';

export type TradingDayPeriod = 'day' | 'week' | 'month' | 'quarter' | 'year' | 'month_of_year';
export type TradingDayDirection = 'start' | 'end';

/** The trading-day trigger as the server stores it (`TradingDayTriggerConfig`,
 *  src/packs/finance/trading_days.py). A positive ordinal counts from the
 *  start of the period, a negative one from its end. */
export interface TradingDayTriggerConfig {
  calendar: string;
  period: TradingDayPeriod;
  /** Month 1-12; present only when period is `month_of_year`. */
  month?: number;
  ordinal: number;
  time: string;
}

export interface TradingDayFormFields {
  td_calendar: string;
  td_period: TradingDayPeriod;
  td_month: string;
  td_direction: TradingDayDirection;
  td_count: string;
  td_time: string;
}

// ── The terms a trading-day trigger is set in ─────────────

export const TRADING_PERIODS: ReadonlyArray<{
  value: TradingDayPeriod;
  labelKey: string;
  limit: number;
}> = [
  { value: 'day', labelKey: 'automation:tradingPeriodDay', limit: 1 },
  { value: 'week', labelKey: 'automation:tradingPeriodWeek', limit: 7 },
  { value: 'month', labelKey: 'automation:tradingPeriodMonth', limit: 31 },
  { value: 'quarter', labelKey: 'automation:tradingPeriodQuarter', limit: 92 },
  { value: 'year', labelKey: 'automation:tradingPeriodYear', limit: 366 },
  { value: 'month_of_year', labelKey: 'automation:tradingPeriodSpecificMonth', limit: 31 },
];

export const TRADING_MONTHS: ReadonlyArray<{ value: string; labelKey: string }> = [
  { value: '1', labelKey: 'automation:tradingMonth1' },
  { value: '2', labelKey: 'automation:tradingMonth2' },
  { value: '3', labelKey: 'automation:tradingMonth3' },
  { value: '4', labelKey: 'automation:tradingMonth4' },
  { value: '5', labelKey: 'automation:tradingMonth5' },
  { value: '6', labelKey: 'automation:tradingMonth6' },
  { value: '7', labelKey: 'automation:tradingMonth7' },
  { value: '8', labelKey: 'automation:tradingMonth8' },
  { value: '9', labelKey: 'automation:tradingMonth9' },
  { value: '10', labelKey: 'automation:tradingMonth10' },
  { value: '11', labelKey: 'automation:tradingMonth11' },
  { value: '12', labelKey: 'automation:tradingMonth12' },
];

export const TRADING_CALENDARS: ReadonlyArray<{ value: string; labelKey: string }> = [
  { value: 'XNYS', labelKey: 'automation:tradingCalendars.XNYS' },
  { value: 'XHKG', labelKey: 'automation:tradingCalendars.XHKG' },
  { value: 'XSHG', labelKey: 'automation:tradingCalendars.XSHG' },
  { value: 'XLON', labelKey: 'automation:tradingCalendars.XLON' },
  { value: 'XTKS', labelKey: 'automation:tradingCalendars.XTKS' },
  { value: 'XTSE', labelKey: 'automation:tradingCalendars.XTSE' },
  { value: 'XASX', labelKey: 'automation:tradingCalendars.XASX' },
  { value: 'XPAR', labelKey: 'automation:tradingCalendars.XPAR' },
  { value: 'XETR', labelKey: 'automation:tradingCalendars.XETR' },
  { value: 'XAMS', labelKey: 'automation:tradingCalendars.XAMS' },
  { value: 'XMIL', labelKey: 'automation:tradingCalendars.XMIL' },
  { value: 'XMAD', labelKey: 'automation:tradingCalendars.XMAD' },
  { value: 'XSWX', labelKey: 'automation:tradingCalendars.XSWX' },
  { value: 'XKRX', labelKey: 'automation:tradingCalendars.XKRX' },
  { value: 'XTAI', labelKey: 'automation:tradingCalendars.XTAI' },
  { value: 'XSES', labelKey: 'automation:tradingCalendars.XSES' },
  { value: 'XBOM', labelKey: 'automation:tradingCalendars.XBOM' },
  { value: 'GLBX', labelKey: 'automation:tradingCalendars.GLBX' },
  { value: 'ALWAYS_24_7', labelKey: 'automation:tradingCalendars.ALWAYS_24_7' },
  { value: 'WEEKDAYS_24_5', labelKey: 'automation:tradingCalendars.WEEKDAYS_24_5' },
];

/** The server's calendar ids (`default_calendar_ids` in market_protocol). */
export const TRADING_CALENDAR_IDS: ReadonlySet<string> = new Set(TRADING_CALENDARS.map((c) => c.value));

export const TRADING_PERIOD_LIMITS: Readonly<Record<TradingDayPeriod, number>> = {
  day: 1,
  week: 7,
  month: 31,
  quarter: 92,
  year: 366,
  month_of_year: 31,
};

const PERIOD_EACH_KEYS: Record<TradingDayPeriod, string> = {
  day: 'automation:tradingEveryDay',
  week: 'automation:tradingEveryWeek',
  month: 'automation:tradingEveryMonth',
  quarter: 'automation:tradingEveryQuarter',
  year: 'automation:tradingEveryYear',
  month_of_year: 'automation:tradingEveryMonth',
};

export const TRADING_TIME_PATTERN = /^([01]\d|2[0-3]):[0-5]\d$/;

export function isTradingDayPeriod(v: unknown): v is TradingDayPeriod {
  return (
    v === 'day' ||
    v === 'week' ||
    v === 'month' ||
    v === 'quarter' ||
    v === 'year' ||
    v === 'month_of_year'
  );
}

function isValidMonth(v: unknown): v is number {
  return typeof v === 'number' && Number.isInteger(v) && v >= 1 && v <= 12;
}

export function isTradingDayTriggerConfig(v: unknown): v is TradingDayTriggerConfig {
  if (v == null || typeof v !== 'object') return false;
  const c = v as Record<string, unknown>;
  return (
    typeof c.calendar === 'string' &&
    TRADING_CALENDAR_IDS.has(c.calendar) &&
    isTradingDayPeriod(c.period) &&
    (c.period === 'month_of_year' ? isValidMonth(c.month) : c.month == null) &&
    typeof c.ordinal === 'number' &&
    Number.isInteger(c.ordinal) &&
    c.ordinal !== 0 &&
    typeof c.time === 'string' &&
    TRADING_TIME_PATTERN.test(c.time)
  );
}

function monthLabel(month: number, t: TFunction): string {
  const option = TRADING_MONTHS.find((m) => m.value === String(month));
  return option ? t(option.labelKey) : String(month);
}

function calendarLabel(calendar: string, t: TFunction): string {
  const option = TRADING_CALENDARS.find((c) => c.value === calendar);
  return option ? t(option.labelKey) : calendar;
}

function periodLabel(period: TradingDayPeriod, t: TFunction): string {
  const option = TRADING_PERIODS.find((p) => p.value === period);
  return option ? t(option.labelKey) : period;
}

function ordinalLabel(ordinal: number, t: TFunction): string {
  if (ordinal === -1) return t('automation:tradingLastDay');
  if (ordinal > 0) return t('automation:tradingDayNth', { count: ordinal, ordinal: true });
  return t('automation:tradingDayFromEnd', { count: Math.abs(ordinal), ordinal: true });
}

/** "Last trading day of each month", or the ordinal and period it names. */
export function tradingDayPhrase(config: TradingDayTriggerConfig, t: TFunction): string {
  if (config.period === 'day') return t('automation:tradingEveryDay');
  if (config.period === 'month_of_year') {
    return t('automation:tradingDayOfMonthOfYear', {
      day: ordinalLabel(config.ordinal, t),
      month: monthLabel(config.month ?? 1, t),
    });
  }
  return t('automation:tradingDayOfPeriod', {
    day: ordinalLabel(config.ordinal, t),
    per: t(PERIOD_EACH_KEYS[config.period]),
  });
}

/** The compact line under an automation's name. The time is the config's
 *  own 24-hour wall time, since the list line fixes no locale. */
export function formatTradingDayLine(config: TradingDayTriggerConfig | null | undefined, t: TFunction): string {
  if (!config || !isTradingDayTriggerConfig(config)) return t('automation:tradingDayFallback');
  return t('automation:tradingDayListLine', {
    phrase: tradingDayPhrase(config, t),
    time: config.time,
    calendar: calendarLabel(config.calendar, t),
  });
}

/** The inspector's sentence. */
export function formatTradingDaySentence(config: TradingDayTriggerConfig | null | undefined, t: TFunction): string {
  if (!config || !isTradingDayTriggerConfig(config)) return t('automation:tradingDayFallback');
  return t('automation:tradingDaySentence', {
    phrase: tradingDayPhrase(config, t),
    time: config.time,
    calendar: calendarLabel(config.calendar, t),
  });
}

/** The form's readout, with the wall time in the reader's clock format and
 *  the zone it is read in named. */
export function formatTradingDayReadout(
  config: TradingDayTriggerConfig,
  t: TFunction,
  timeText: string,
  zoneName: string,
): string {
  return t('automation:tradingDayReadout', {
    phrase: tradingDayPhrase(config, t),
    time: timeText,
    zone: zoneName,
    calendar: calendarLabel(config.calendar, t),
  });
}

/** The calendar's name in the reader's language. */
export function tradingCalendarName(calendar: string, t: TFunction): string {
  return calendarLabel(calendar, t);
}

/** The period's name in the reader's language. */
export function tradingPeriodName(period: TradingDayPeriod, t: TFunction): string {
  return periodLabel(period, t);
}

const asTradingDay = (config: unknown) => config as TradingDayTriggerConfig | null | undefined;

/** The server's `trading_day` trigger: a run on the first, last or nth
 *  trading day of a period on a market calendar, at a wall time. */
export const tradingDayKind: TriggerKindEntry = {
  place: 'end',
  labelKey: 'automation:triggerTradingDay',
  line: (config, t) => formatTradingDayLine(asTradingDay(config), t),
  sentence: (config, t) => formatTradingDaySentence(asTradingDay(config), t),
};
