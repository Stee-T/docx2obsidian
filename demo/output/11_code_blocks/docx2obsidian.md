# Code Blocks

Three real blocks and two lookalikes.

``` python
def load(path):
    with open(path) as f:
        return f.read()
```

Plain separator paragraph.

``` python
def save(path, data):
    with open(path, 'w') as f:
        f.write(data)
```

Another separator.

``` python
for i in range(3):
    print(i)
```

Separator before the pseudo block.

> [!pseudo]
>
> loop $i\  = \ 1..n$ : emit
>
> end loop
>

Separator after the pseudo block.

Note: the constant k counts the retry attempts.
