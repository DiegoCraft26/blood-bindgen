// skipped: g: by-value field of unsupported type struct p
// skipped: p: packed or aligned struct
struct __attribute__((packed)) p { char a; int b; };
int f(struct p *x);
int g(struct p x);
