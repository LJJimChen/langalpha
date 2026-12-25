import type { AutomationCardsPart } from '@/packs/slots/automationCards';
import { priceCard } from '../automations/cards';
import { tradingDayCard } from '../automations/tradingDayCard';

const automationCards: AutomationCardsPart = {
  kinds: { price: priceCard, trading_day: tradingDayCard },
};

export default automationCards;
