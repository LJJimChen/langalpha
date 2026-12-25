import type { AutomationFormsPart } from '@/packs/slots/automationForms';
import { MARKET_MOMENTS } from '../automations/moments';
import { checkSymbolFilled, fillSymbol, priceForm } from '../automations/priceForm';
import { FINANCE_TEMPLATES } from '../automations/templates';
import { tradingDayForm } from '../automations/tradingDayForm';

const automationForms: AutomationFormsPart = {
  kinds: { price: priceForm, trading_day: tradingDayForm },
  instruction: { fill: fillSymbol, check: checkSymbolFilled },
  templates: FINANCE_TEMPLATES,
  moments: MARKET_MOMENTS,
};

export default automationForms;
