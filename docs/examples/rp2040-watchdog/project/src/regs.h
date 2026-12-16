/* RP2040 のレジスタ定義（使うものだけ） */
#ifndef REGS_H
#define REGS_H
#include <stdint.h>

#define REG32(addr) (*(volatile uint32_t *)(addr))

#define RESETS_BASE      0x4000c000u
#define RESETS_RESET      REG32(RESETS_BASE + 0x0)
#define RESETS_RESET_DONE REG32(RESETS_BASE + 0x8)
#define RESET_IO_BANK0    (1u << 5)

#define IO_BANK0_BASE    0x40014000u
#define GPIO25_CTRL      REG32(IO_BANK0_BASE + 0x0cc)

#define SIO_BASE         0xd0000000u
#define SIO_GPIO_OUT_XOR REG32(SIO_BASE + 0x01c)
#define SIO_GPIO_OE_SET  REG32(SIO_BASE + 0x024)

#endif
