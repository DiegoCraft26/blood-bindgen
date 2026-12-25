enum { X1, X2 = 1<<30 };
typedef enum { N1 = -5, N2 } neg;
enum big { BB = 0x1ffffffffLL };
neg f(neg n);
enum big g(enum big b);
typedef struct { neg n; enum big b; } es;
es h(es e);
