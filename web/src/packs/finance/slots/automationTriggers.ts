import type { AutomationTriggersPart } from '@/packs/slots/automationTriggers';
import { priceKind } from '../automations/kind';
import { tradingDayKind } from '../automations/tradingDay';

const automationTriggers: AutomationTriggersPart = {
  // The server's trigger types of the finance pack (`automation_triggers`, src/packs/finance/pack.py).
  kinds: { price: priceKind, trading_day: tradingDayKind },
};

export default automationTriggers;
