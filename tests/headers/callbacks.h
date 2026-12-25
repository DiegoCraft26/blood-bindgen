// skipped: current: pointer to a function pointer
// skipped: getc2: returns a function pointer
typedef int (*cmp)(const void *, const void *);
void srt(void *b, unsigned long n, unsigned long s, cmp c);
typedef struct { cmp c; void (*done)(void *); } ops;
int reg(const ops *o);
cmp getc2(void);
void current(cmp *out);
void sig(void (*f)(int, struct zz *));
