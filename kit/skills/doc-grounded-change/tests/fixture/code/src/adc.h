#ifndef ADC_H
#define ADC_H
#include <stdint.h>

void adc_init(void);
uint16_t adc_read(void);
void adc_calibrate(void);
void delay_us(uint32_t us);

#endif
