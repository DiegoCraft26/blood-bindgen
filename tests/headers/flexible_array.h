// skipped: fl: type char[]
// skipped: zz: zero-length array
typedef struct { int n; char data[]; } fl;
int f(fl *x);
typedef struct {int n; int z[0];} zz;
int g(zz*x);
