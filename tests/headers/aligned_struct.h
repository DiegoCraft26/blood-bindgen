// skipped: al: packed or aligned struct
// skipped: g: by-value field of unsupported type struct al
struct __attribute__((aligned(16))) al { int b; };
int f(struct al *x);
struct al g(struct al x);
