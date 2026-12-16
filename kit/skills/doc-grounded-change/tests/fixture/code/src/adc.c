#include "regs.h"
#include "adc.h"

void adc_init(void)
{
    PCC_ENR |= PCC_ENR_ADCEN;
    PORTA_MODE |= (3UL << 0);
    ADC_CTRL &= ~ADC_CTRL_CONT;
    adc_calibrate();
    ADC_CTRL |= ADC_CTRL_ADON;
    delay_us(10);
}

uint16_t adc_read(void)
{
    ADC_CTRL |= ADC_CTRL_SWSTART;
    while ((ADC_ST & ADC_ST_EOC) == 0UL) {
    }
    return (uint16_t)ADC_DAT;
}
