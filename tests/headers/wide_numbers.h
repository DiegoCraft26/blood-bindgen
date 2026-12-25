// skipped: cx: type _Complex double
// skipped: i128: type __int128
// skipped: ld: type long double
// skipped: sl: type long double
long double ld(long double x);
__int128 i128(__int128 x);
_Complex double cx(_Complex double x);
typedef struct { long double z; int k; } sl;
sl *mk(void);
int us(sl *);
