namespace Demo.Sql;

public class ParseFailure
{
    public async Task Purge()
    {
        await _db.ExecuteAsync("DELETE FROM dbo.Fila OUTPUT deleted.Id WHERE Lote = @p0 AND Situacao = 'processada com sucesso' AND Origem = 'integracao noturna de pedidos'");
    }
}
