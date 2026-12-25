import type { TFunction } from 'i18next';
import type { AutomationCardKind, TriggerFact } from '@/packs/slots/automationCards';
import { formatTradingDayLine, isTradingDayTriggerConfig } from './tradingDay';

/** The trading day and its wall time, with the calendar it is read on. */
function tradingDayFacts(config: unknown, t: TFunction): TriggerFact[] {
  const trigger = isTradingDayTriggerConfig(config) ? config : null;
  return [{ label: t('toolArtifact:trigger'), value: formatTradingDayLine(trigger, t) }];
}

/** How the chat's cards speak of a trading-day automation. */
export const tradingDayCard: AutomationCardKind = {
  nounKey: 'toolArtifact:tradingDayTrigger',
  facts: tradingDayFacts,
};
