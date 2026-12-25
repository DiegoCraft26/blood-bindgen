// skipped: an: anonymous struct
typedef struct { int a; struct { int b; int c; } in; struct { int d; }; } an;
int f(an *x);
