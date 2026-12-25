struct outer { struct inner { int a; char b; } i[3]; struct inner j; };
struct outer f(struct outer x);
