import os

# NumPy yüklenmeden önce ayarlanmalıdır. OpenBLAS her çekirdek için tampon
# ayırır (16 çekirdekte yaklaşık 500 MB); burada yalnızca 3×3 matrisler
# çarpıldığı için tek iş parçacığı yeterlidir.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
