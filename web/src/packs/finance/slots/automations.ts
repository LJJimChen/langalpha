import type { AutomationsPart } from '@/packs/slots/automations';
import { MeterMark, PriceFields, PriceReadout, RetriggerRows } from '../automations/PriceTrigger';
import { TradingDayFields, TradingDayMark, TradingDayReadout } from '../automations/TradingDayTrigger';
import { usePriceReadings } from '../automations/readings';

const automations: AutomationsPart = {
  views: {
    price: {
      Mark: MeterMark,
      cadenceKey: 'automation:cadencePrice',
      Fields: PriceFields,
      Readout: PriceReadout,
      MoreRows: RetriggerRows,
    },
    trading_day: {
      Mark: TradingDayMark,
      cadenceKey: 'automation:cadenceTradingDay',
      Fields: TradingDayFields,
      Readout: TradingDayReadout,
    },
  },
  useReadings: usePriceReadings,
};

export default automations;
