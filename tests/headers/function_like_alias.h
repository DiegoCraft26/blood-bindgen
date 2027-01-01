// has: fn SWAP_X(x: u16) -> u16 = "bswap_16"
// has: fn ADD(a: u16, b: u16) -> u16 = "addtwo"
// skipped: OTHER: function-like macro
#include <stdint.h>
uint16_t bswap_16(uint16_t x);
uint16_t addtwo(uint16_t a, uint16_t b);
#define SWAP_X(x) bswap_16(x)
#define ADD(a, b) addtwo(a, b)
#define OTHER(x) bswap_16((x))
