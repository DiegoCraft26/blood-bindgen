#include <stdbool.h>
#include <stdint.h>
typedef struct { bool a; int8_t b; uint64_t c; bool d[3]; } bs;
bool f(bool x, bs *y);
bs g(bs x);
uint8_t h(uint8_t a, int16_t b);
