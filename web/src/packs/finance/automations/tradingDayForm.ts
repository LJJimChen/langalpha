import type { TriggerForm } from '@/packs/slots/automationForms';
import type { FormProblem, FormState } from '@/pages/Automations/utils/form';
import type { Automation } from '@/types/automation';
import {
  TRADING_CALENDAR_IDS,
  TRADING_PERIOD_LIMITS,
  TRADING_TIME_PATTERN,
  isTradingDayPeriod,
  type TradingDayFormFields,
  type TradingDayPeriod,
  type TradingDayTriggerConfig,
} from './tradingDay';

/** The trading-day fields as a new form holds them: the last US trading day
 *  of each month, nine in the morning on the reader's clock. */
const TRADING_DAY_DEFAULTS: TradingDayFormFields = {
  td_calendar: 'XNYS',
  td_period: 'month',
  td_month: '1',
  td_direction: 'end',
  td_count: '1',
  td_time: '09:00',
};

/** The fields a trading-day trigger is built from. `timezone` is here too:
 *  the wall time is read in the automation's zone, and an edit that moves it
 *  reschedules the run. */
const TRADING_DAY_FIELDS = [
  'td_calendar',
  'td_period',
  'td_month',
  'td_direction',
  'td_count',
  'td_time',
  'timezone',
] as const;

/** The trading-day fields as a trading-day automation sets them. */
function readTradingDayFields(automation: Automation): TradingDayFormFields {
  // Read as far as it goes: a config the agent wrote may lack a part.
  const tc = automation.trigger_config as Partial<TradingDayTriggerConfig> | null;
  const ordinal =
    typeof tc?.ordinal === 'number' && Number.isInteger(tc.ordinal) && tc.ordinal !== 0 ? tc.ordinal : -1;
  const period: TradingDayPeriod = isTradingDayPeriod(tc?.period) ? tc.period : 'month';
  const calendar =
    typeof tc?.calendar === 'string' && TRADING_CALENDAR_IDS.has(tc.calendar) ? tc.calendar : 'XNYS';
  const month =
    typeof tc?.month === 'number' && Number.isInteger(tc.month) && tc.month >= 1 && tc.month <= 12
      ? String(tc.month)
      : '1';
  const time = typeof tc?.time === 'string' && TRADING_TIME_PATTERN.test(tc.time) ? tc.time : '09:00';
  return {
    td_calendar: calendar,
    td_period: period,
    td_month: period === 'month_of_year' ? month : '1',
    td_direction: period === 'day' || ordinal > 0 ? 'start' : 'end',
    td_count: period === 'day' ? '1' : String(Math.abs(ordinal)),
    td_time: time,
  };
}

function wholeCount(text: string): number | null {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const n = Number(trimmed);
  return Number.isSafeInteger(n) && n >= 1 ? n : null;
}

function wholeMonth(text: string): number | null {
  const n = wholeCount(text);
  return n !== null && n <= 12 ? n : null;
}

/** The server's rules for a trading-day trigger. */
function validateTradingDay(form: FormState): FormProblem | null {
  if (!TRADING_CALENDAR_IDS.has(form.td_calendar)) {
    return { messageKey: 'automation:tradingCalendarInvalid', section: 'when' };
  }
  if (!isTradingDayPeriod(form.td_period)) {
    return { messageKey: 'automation:tradingPeriodInvalid', section: 'when' };
  }
  if (form.td_period === 'month_of_year' && wholeMonth(form.td_month) === null) {
    return { messageKey: 'automation:tradingMonthInvalid', section: 'when' };
  }
  const count = wholeCount(form.td_count);
  if (form.td_period !== 'day' && (count === null || count > TRADING_PERIOD_LIMITS[form.td_period])) {
    return { messageKey: 'automation:tradingDayNumberInvalid', section: 'when' };
  }
  if (!TRADING_TIME_PATTERN.test(form.td_time)) {
    return { messageKey: 'automation:tradingTimeInvalid', section: 'when' };
  }
  return null;
}

/** The trading-day fields of the form as the trigger config the server
 *  stores. */
export function formToTradingDayConfig(form: FormState): TradingDayTriggerConfig {
  const count = wholeCount(form.td_count) ?? 1;
  const period = isTradingDayPeriod(form.td_period) ? form.td_period : 'month';
  const month = wholeMonth(form.td_month) ?? 1;
  return {
    calendar: form.td_calendar,
    period,
    ...(period === 'month_of_year' ? { month } : {}),
    ordinal: period === 'day' ? 1 : form.td_direction === 'end' ? -count : count,
    time: TRADING_TIME_PATTERN.test(form.td_time) ? form.td_time : '09:00',
  };
}

/** The trading-day trigger as the form reads and writes it. */
export const tradingDayForm: TriggerForm = {
  defaults: TRADING_DAY_DEFAULTS,
  read: readTradingDayFields,
  fields: TRADING_DAY_FIELDS,
  validate: validateTradingDay,
  body: (form) => ({ trigger_config: formToTradingDayConfig(form), timezone: form.timezone }),
  update: (form) => ({ trigger_config: formToTradingDayConfig(form), timezone: form.timezone }),
};
