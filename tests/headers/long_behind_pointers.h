// skipped: mk: returns a function pointer
struct limits { unsigned long max; long min; };
struct limits *get_limits(void);
unsigned long *get_ids(int *count);
void on_size(void (*f)(unsigned long *size));
void (*mk(void))(int);
