/* QX100 レジスタ定義（試験用の架空デバイス） */
#ifndef REGS_H
#define REGS_H
#include <stdint.h>

#define REG32(addr) (*(volatile uint32_t *)(addr))

#define ADC_BASE 0x40012400UL
#define ADC_CTRL REG32(ADC_BASE + 0x00UL)
#define ADC_CFG  REG32(ADC_BASE + 0x04UL)
#define ADC_SMPR REG32(ADC_BASE + 0x08UL)
#define ADC_IER  REG32(ADC_BASE + 0x0CUL)
#define ADC_ST   REG32(ADC_BASE + 0x10UL)
#define ADC_DAT  REG32(ADC_BASE + 0x14UL)

#define ADC_CTRL_ADON    (1UL << 0)
#define ADC_CTRL_CONT    (1UL << 1)
#define ADC_CTRL_SWSTART (1UL << 2)
#define ADC_CTRL_CAL     (1UL << 3)
#define ADC_CFG_DMAEN    (1UL << 0)
#define ADC_CFG_DMACIRC  (1UL << 1)
#define ADC_ST_EOC       (1UL << 0)

#define PCC_ENR       REG32(0x40021018UL)
#define PCC_ENR_ADCEN (1UL << 9)
#define PORTA_MODE    REG32(0x40010800UL)

#endif
