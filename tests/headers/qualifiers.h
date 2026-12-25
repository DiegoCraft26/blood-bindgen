// skipped: vs: type _Atomic(int)
typedef struct { volatile int a; const int b; _Atomic int c; } vs;
int f(vs *x);
int g(volatile int *p);
int h(int *restrict p);
