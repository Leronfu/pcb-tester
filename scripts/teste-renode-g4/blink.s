@ STM32G431 só com registos: HSE de 8 MHz, PLL a 170 MHz, SysTick de 1 ms e o PB5 a mudar a cada 100 ms.
@ É o firmware do teste `test_g4_no_renode_a_serio` (tests/test_renode.py), que o tem já em bytes:
@   arm-none-eabi-as -mcpu=cortex-m4 -mthumb blink.s -o b.o && arm-none-eabi-ld -Ttext=0x08000000 b.o -o b.elf
@   arm-none-eabi-objcopy -O binary b.elf b.bin && xxd -p b.bin
    .syntax unified
    .thumb
    .word 0x20005000
    .word inicio + 1
inicio:
    ldr r0, =0x40021000        @ RCC
    ldr r1, =0x00010100        @ CR: HSION, HSEON
    str r1, [r0]
1:  ldr r2, [r0]
    lsls r2, r2, #14           @ HSERDY
    bpl 1b
    ldr r2, =0x01005513        @ PLLCFGR: HSE, M = 2, N = 85, R = 2
    str r2, [r0, #0x0C]
    ldr r1, =0x01010100        @ PLLON
    str r1, [r0]
2:  ldr r2, [r0]
    lsls r2, r2, #6            @ PLLRDY
    bpl 2b
    movs r2, #3                @ SYSCLK = PLL
    str r2, [r0, #0x08]
    ldr r3, =0xE000E010        @ SysTick
    ldr r1, =169999
    str r1, [r3, #4]
    movs r1, #5
    str r1, [r3]
    ldr r4, =0x48000400        @ GPIOB: PB5 em saída
    ldr r1, =0x00000400
    str r1, [r4]
3:  movs r5, #100
4:  ldr r2, [r3]
    lsls r2, r2, #15           @ COUNTFLAG
    bpl 4b
    subs r5, #1
    bne 4b
    ldr r2, [r4, #0x14]
    movs r1, #32
    eors r2, r1
    str r2, [r4, #0x14]
    b 3b
