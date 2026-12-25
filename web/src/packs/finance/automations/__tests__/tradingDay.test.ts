import { describe, it, expect } from 'vitest';
import i18n from '@/i18n';
import type { Automation } from '@/types/automation';
import type { FormState } from '@/pages/Automations/utils/form';
import { formatTradingDayLine, isTradingDayTriggerConfig } from '../tradingDay';
import { formToTradingDayConfig, tradingDayForm } from '../tradingDayForm';

const en = i18n.getFixedT('en-US');
const zh = i18n.getFixedT('zh-CN');

const marchConfig = {
  calendar: 'XNYS',
  period: 'month_of_year' as const,
  month: 3,
  ordinal: 3,
  time: '09:30',
};

describe('trading day in a selected month each year', () => {
  it('accepts a month only for month_of_year', () => {
    expect(isTradingDayTriggerConfig(marchConfig)).toBe(true);
    expect(isTradingDayTriggerConfig({ ...marchConfig, month: undefined })).toBe(false);
    expect(
      isTradingDayTriggerConfig({
        calendar: 'XNYS',
        period: 'month',
        month: 3,
        ordinal: 1,
        time: '09:30',
      }),
    ).toBe(false);
  });

  it('formats the chosen month and ordinal in both languages', () => {
    expect(formatTradingDayLine(marchConfig, en)).toBe(
      'the 3rd trading day of March each year at 09:30 · New York (NYSE)',
    );
    expect(formatTradingDayLine(marchConfig, zh)).toBe(
      '每年3月的第 3 个交易日 09:30 · 纽约（纽交所）',
    );
  });

  it('reads the chosen month back and writes it into the trigger config', () => {
    const read = tradingDayForm.read({ trigger_config: marchConfig } as unknown as Automation);
    expect(read.td_period).toBe('month_of_year');
    expect(read.td_month).toBe('3');

    const form = {
      ...read,
      td_time: '09:30',
      timezone: 'America/New_York',
    } as unknown as FormState;
    expect(formToTradingDayConfig(form)).toEqual(marchConfig);
  });
});
