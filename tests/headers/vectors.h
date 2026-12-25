// skipped: f: type v4
// skipped: sv: type v4
typedef float v4 __attribute__((vector_size(16)));
v4 f(v4 x);
typedef struct { v4 a; } sv;
int g(sv *x);
