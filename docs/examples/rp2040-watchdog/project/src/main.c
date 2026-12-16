#include "regs.h"

#define LED_PIN 25u

/* 起動コードで clk_ref = 12 MHz（水晶発振）、clk_sys = 125 MHz に設定済み */

static void gpio_init_led(void)
{
    RESETS_RESET &= ~RESET_IO_BANK0;
    while (!(RESETS_RESET_DONE & RESET_IO_BANK0)) {
    }
    GPIO25_CTRL = 5u; /* SIO */
    SIO_GPIO_OE_SET = 1u << LED_PIN;
}

static void control_task(void)
{
    SIO_GPIO_OUT_XOR = 1u << LED_PIN;
}

static void delay(volatile uint32_t n)
{
    while (n--) {
    }
}

int main(void)
{
    gpio_init_led();
    for (;;) {
        control_task();
        delay(1000000u);
    }
}
