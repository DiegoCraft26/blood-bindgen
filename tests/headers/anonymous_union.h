// skipped: au: union
typedef struct { int a; union { int i; float f; }; } au;
int f(au *x);
au *mk(void);
